#!/usr/bin/env python
"""Fetch the real, openly licensed (and free-licence stock) creative set for the Creative Intelligence demo.

Downloads every creative from its original open source, re-checks the item's own license field
where it is machine-readable, transcodes / resizes into ``assets/creatives/`` and writes:

* ``assets/manifest.json``       one record per creative (docs/CONTRACTS.md section 1 + rights fields)
* ``assets/ATTRIBUTION.md``      title, source, license and credit line for every asset
* ``assets/dataset_labels.json`` reference labels shipped with an open dataset (``source = "dataset"``)
* ``assets/captions/*.srt``      captions, time-shifted to the excerpt, where the source publishes them
* ``assets/contact_sheet.png``   image thumbnails + 3 frames per video, for a visual check

Deterministic and re-runnable: the catalog below is fixed (creative ids follow catalog order, so an
item that fails leaves a gap rather than renumbering everything after it), Hugging Face datasets are
pinned to a revision, raw downloads and verified source metadata are cached outside the repo, and
existing output files are skipped. Re-running with a warm cache needs no network.

Usage::

    .venv/bin/python scripts/fetch_assets.py                  # fetch / build everything
    .venv/bin/python scripts/fetch_assets.py --refresh-meta   # re-verify licenses online
    .venv/bin/python scripts/fetch_assets.py --force          # rebuild output files

Requires: httpx, pillow, numpy, pandas, pyarrow, av (PyAV) and imageio-ffmpeg (ffmpeg with libx264).

Video encoding: H.264 (yuv420p, CRF 23 capped by a per-clip bitrate budget so every file stays under
~10 MB; single-threaded x264 so a rebuild is bit-identical) + AAC 128 kb/s stereo, max 1280 px wide,
faststart MP4, at most 60 s. Excerpts / trims are the only edits; nothing is overlaid or re-edited.
Images: at most 1568 px on the long side (originals kept byte-for-byte when already small enough).

Selection notes (screened, not included):
* Prelinger: tobacco (Lucky Strike, Newport, Montclair, Hit Parade), alcohol (Labatt's, Alexis Lichine,
  Schmidt's), medicines / oral-care drugs (Vicks NyQuil, Micrin, Dentu-Creme), political (Eisenhower
  spots) are excluded by policy. Also screened out after a visual check: GE_blender (72 s, over the
  60 s limit), genteel_baby_bath (infant bathing scenes), loop_a_lot (a performer who may be a
  celebrity), ExtraEss1938 (big live oil-company mark), plus further toy spots to keep the category mix.
* Blender: the first Tears of Steel excerpt choice (3:10-3:27) was replaced because it shows a rifle
  aimed at the camera; the 4:51-5:09 excerpt has dialogue and no weapons.
* Government: CDC "Tips From Former Smokers"/MCRC ads, celebrity PSAs, Smokey Bear and other
  character IP are not used.
* Second batch (CR-0078 onward): the Contra Labs dataset has 35 rows in its only revision, all used, so
  no more Contra images (and no more dataset labels). Screened out after a visual check: the Lux leaflet
  (Wellcome L0069079, racist caricature of two children), ivory_soap (infant bathing scene),
  post_grape-nuts_flakes (box art shows a baseball player who may be a real athlete), the WPA "Goodbye
  Hollywood!" poster (the LoC scan is one half of a two-sheet poster). Rejected by the checks: Palmolive
  (LoC 2017649648, rights status not evaluated), La Samaritaine (AIC 16907, image server returned 403),
  amc_jeep (85 s), rca_victor (67 s) and Westinghouse_2 (613 s): too long to trim to 60 s.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import logging
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import quote

import httpx

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
CREATIVES = ASSETS / "creatives"
CAPTIONS = ASSETS / "captions"
MANIFEST = ASSETS / "manifest.json"
ATTRIBUTION = ASSETS / "ATTRIBUTION.md"
DATASET_LABELS = ASSETS / "dataset_labels.json"
CONTACT_SHEET = ASSETS / "contact_sheet.png"
DEFAULT_CACHE = Path(os.environ.get("CI_ASSET_CACHE", Path.home() / ".cache" / "creative_intel_assets"))

sys.path.insert(0, str(ROOT / "src"))
from creative_intel import taxonomy as tx  # noqa: E402

# Generic, descriptive User-Agent (Wikimedia requires a contact URL in the UA; no personal data).
USER_AGENT = "OpenLicenseAssetFetcher/1.0 (https://www.databricks.com; demo asset download script) python-httpx"

MAX_VIDEO_S = 60.0          # hard limit for every video
TRIM_TARGET_S = 59.9        # spots slightly longer than 60 s are trimmed symmetrically to this
MAX_VIDEO_WIDTH = 1280
VIDEO_SIZE_BUDGET = 9.5e6   # bytes; drives the per-clip max bitrate
AUDIO_BITRATE = 128_000
MAX_IMAGE_SIDE = 1568

PRELINGER_REPO = "davanstrien/prelinger-archives-open"
PRELINGER_REV = "627415ca1c1cd03d2f9ecb72fb45c80c19488377"
CONTRA_REPO = "contralabs/creative-ad-design-dataset"
CONTRA_REV = "b2746943dbdaab5b819312be3b315c3d6973298c"
CONTRA_REV_DATE = "2026-07-22T00:01:20Z"  # last_modified of the pinned revision (used as extracted_at)

LICENSE_URLS = {
    "Public Domain": "https://creativecommons.org/publicdomain/mark/1.0/",
    "CC0 1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "CC BY 3.0": "https://creativecommons.org/licenses/by/3.0/",
    "CC BY 4.0": "https://creativecommons.org/licenses/by/4.0/",
    # free-licence stock (not Creative Commons): free for commercial use, no attribution required, but the items
    # may not be resold or redistributed as stock. Used only for the modern vertical social batch (CR-0104 onward).
    "Mixkit Free License": "https://mixkit.co/license/#videoFree",
}
MIXKIT_MUSIC_LICENSE_URL = "https://mixkit.co/license/#musicFree"

# Creative ids this copy of the project does not fetch. Ids are positional (CR-0001 is CATALOG[0]), so an item is
# excluded here rather than deleted from CATALOG, which would renumber every later creative. Both main() and
# fetch_into() skip them. A copy of the project may list items here whose licence does not suit its use.
EXCLUDED: frozenset[str] = frozenset({'CR-0027', 'CR-0028'})

log = logging.getLogger("fetch_assets")


class LicenseError(RuntimeError):
    """The item's own license field does not allow its use in this demo."""


# =============================================================================================
# Campaigns: one per advertiser / collection grouping
# =============================================================================================
CAMPAIGNS: dict[str, tuple[str, str]] = {
    # key: (campaign_id, campaign_name)
    "prelinger_food": ("CMP-01", "Prelinger TV & screen ads: food and grocery"),
    "prelinger_home": ("CMP-02", "Prelinger TV & screen ads: home and household"),
    "prelinger_toys": ("CMP-03", "Prelinger TV ads: toys"),
    "prelinger_misc": ("CMP-04", "Prelinger TV & screen ads: travel, auto, tech, beauty"),
    "cdc_flu": ("CMP-05", "CDC: flu vaccination"),
    "cdc_awareness": ("CMP-06", "CDC: health awareness"),
    "us_gov_info": ("CMP-07", "U.S. federal public information (Navy AFN, NASA)"),
    "blender": ("CMP-08", "Blender Foundation open movies"),
    "contra_beauty": ("CMP-09", "Contra Labs fictional brands: beauty and personal care"),
    "contra_wellness": ("CMP-10", "Contra Labs fictional brands: food, drink and wellness"),
    "contra_fashion": ("CMP-11", "Contra Labs fictional brands: fashion and accessories"),
    "contra_home": ("CMP-12", "Contra Labs fictional brands: home, baby and kids"),
    "contra_outdoor": ("CMP-13", "Contra Labs fictional brands: outdoor, pets and tech"),
    "wpa_posters": ("CMP-14", "WPA Federal Art Project posters (Library of Congress)"),
    "early_auto": ("CMP-15", "Early automobile print ads (pre-1931)"),
    "vintage_print": ("CMP-16", "Vintage posters and print ads (public domain)"),
    "cc0_photos": ("CMP-17", "Unbranded lifestyle photos (CC0)"),
    "social_beauty": ("CMP-18", "Modern vertical social: beauty and fashion (stock)"),
    "social_food": ("CMP-19", "Modern vertical social: food and drink (stock)"),
    "social_active": ("CMP-20", "Modern vertical social: fitness, audio and tech (stock)"),
    "social_lifestyle": ("CMP-21", "Modern vertical social: home, gifting and fun (stock)"),
    "social_photos": ("CMP-22", "Modern product photos for social feeds (CC0)"),
}


# =============================================================================================
# Catalog (fixed order = creative id order)
# =============================================================================================
@dataclass
class Item:
    key: str                  # stable slug; output file stem
    kind: str                 # prelinger | commons_video | nasa | blender_remote | contra | loc | commons_image | aic
    title: str
    brand: str
    product_category: str
    campaign: str
    ref: str = ""             # source identifier (archive.org id, Commons file title, LoC id, AIC id, ...)
    start: Optional[float] = None     # excerpt start (s)
    duration: Optional[float] = None  # excerpt length (s)
    print_kind: str = "poster"        # tall images: poster_portrait or print_portrait
    attribution: Optional[str] = None  # exact required credit line (CC BY)
    credit: Optional[str] = None       # human-readable credit (also for public domain / CC0 items)
    notes: str = ""                   # item-specific rights notes
    extra: dict = field(default_factory=dict)


PRELINGER = [
    # ia id, title, brand, category, campaign, notes
    ("jet_national", "Jet National Commercial", "Jet National", "travel", "prelinger_misc", ""),
    ("kelloggs_variety_pak", "Kellogg's Variety Pak Commercial", "Kellogg's", "food", "prelinger_food",
     "Kellogg's is a live trademark."),
    ("sunbeam_commercial_6", "Sunbeam Bread Commercial #6", "Sunbeam Bread", "bakery", "prelinger_food",
     "Sunbeam and the Little Miss Sunbeam character are trademarks of their owner."),
    ("OldVirginiaP", "Old Virginia Preserves Commercial", "Old Virginia", "food", "prelinger_food", ""),
    ("Klear_2", "Klear Floor Wax Commercial", "Klear", "household", "prelinger_home", ""),
    ("lucky_margarine", "Good Luck Margarine Commercial", "Good Luck", "food", "prelinger_food", ""),
    ("ideal_dolls_4", "Ideal Doll Commercial #4", "Ideal", "toys", "prelinger_toys", ""),
    ("allen_carpet", "Allen Carpet Commercial", "Allen Carpets", "home_furnishings", "prelinger_home", ""),
    ("tupperware", "Tupperware Commercial #1", "Tupperware", "household", "prelinger_home",
     "Tupperware is a live trademark; the spot also shows Volupte compacts."),
    ("sharp_calculator_2", "Sharp ELSI-8 Calculator Commercial", "Sharp", "electronics", "prelinger_misc",
     "Sharp is a live trademark."),
    ("wonder_bread", "Wonder Bread Commercial", "Wonder", "bakery", "prelinger_food",
     "Wonder is a live trademark."),
    ("TripThe1939", "The Trip (1940 Chevrolet screen ad)", "Chevrolet", "automotive", "prelinger_misc",
     "Chevrolet is a live trademark of General Motors."),
    ("gilbert_slot_racers", "Gilbert Slot Car Racers Commercial", "Gilbert", "toys", "prelinger_toys", ""),
    ("aurora_drag_race_set", "Aurora Stunt and Drag Race Set Commercial", "Aurora", "toys", "prelinger_toys", ""),
    ("abolene_cream", "Abolene Cream Commercial", "Abolene", "beauty", "prelinger_misc", ""),
    ("Nonesuch1934", "Nonesuch Coffee Ad (1934 screen ad)", "None Such Coffee", "coffee", "prelinger_food", ""),
    ("PartyMag1938", "Party Magic (Beich screen ad, \"Whiz\" bar)", "Beich", "confectionery", "prelinger_food", ""),
    ("TimeSave1936", "Time Savers for House Makers (Quick Elastic screen ad)", "Quick Elastic", "household",
     "prelinger_home", ""),
]

CDC_NOTE = ("U.S. federal government work (Centers for Disease Control and Prevention), public domain in the "
            "U.S. (17 U.S.C. 105). Content unaltered apart from transcoding. Use does not imply CDC/HHS "
            "endorsement; CDC/HHS names and logos must not be used to suggest endorsement. Performers appear; "
            "no endorsement implied.")
DVIDS_DISCLAIMER = ("The appearance of U.S. Department of War (DoW) visual information does not imply or "
                    "constitute DoW endorsement.")
NASA_NOTE = ("NASA media is generally not subject to U.S. copyright (NASA Images and Media Usage Guidelines). "
             "NASA does not endorse any product or service; the NASA insignia and logos are protected and must "
             "not be used to imply endorsement. Features NASA astronaut Nick Hague: identifiable NASA "
             "personnel may not be used to imply endorsement. Credit: NASA. Trimmed by 0.07 s at each end to "
             "fit 60 s and transcoded.")
TOS_NOTE = ("CC BY 3.0. Excerpt of the film, transcoded; captions are the matching portion of the official "
            "English subtitles, time-shifted to the excerpt. Actors keep their personality rights: per the "
            "Blender Foundation the film is \"OK for technical demos\" but \"not to use the actor for making a "
            "commercial\"; do not use the actors' likeness to promote a product or service. The film's credit "
            "scroll is not part of the excerpt: show the credit line wherever the clip is shown.")

VIDEOS: list[Item] = [
    *[Item(key=f"prelinger_{i}", kind="prelinger", ref=i, title=t, brand=b, product_category=c, campaign=cmp,
           notes=n) for i, t, b, c, cmp, n in PRELINGER],
    Item(key="cdc_flu_can_be_very_serious_15", kind="commons_video", ref="File:Flu Can Be Very Serious (-15).webm",
         credit="Centers for Disease Control and Prevention (CDC)",
         title="Flu Can Be Very Serious (:15)", brand="CDC", product_category="public_health", campaign="cdc_flu",
         notes=CDC_NOTE),
    Item(key="cdc_flu_vaccine_protects_30", kind="commons_video",
         ref="File:Flu Can Be Very Serious \u2013 Flu Vaccine Protects (-30 ).webm",
         credit="Centers for Disease Control and Prevention (CDC)",
         title="Flu Can Be Very Serious \u2013 Flu Vaccine Protects (:30)", brand="CDC",
         product_category="public_health", campaign="cdc_flu", notes=CDC_NOTE),
    Item(key="cdc_domino_effect_short", kind="commons_video", ref="File:The Domino Effect (short).webm",
         credit="Centers for Disease Control and Prevention (CDC)",
         title="The Domino Effect (short) \u2013 sepsis awareness", brand="CDC", product_category="public_health",
         campaign="cdc_awareness", notes=CDC_NOTE),
    Item(key="cdc_the_right_tool", kind="commons_video", ref="File:The Right Tool.webm",
         credit="Centers for Disease Control and Prevention (CDC)",
         title="The Right Tool \u2013 antibiotic awareness", brand="CDC", product_category="public_health",
         campaign="cdc_awareness", notes=CDC_NOTE),
    Item(key="cdc_excuses", kind="commons_video", ref="File:Excuses.webm",
         credit="Centers for Disease Control and Prevention (CDC)",
         title="Excuses \u2013 hepatitis B testing", brand="CDC", product_category="public_health",
         campaign="cdc_awareness", notes=CDC_NOTE),
    Item(key="afn_naples_prep_and_plate", kind="commons_video",
         ref="File:AFN Naples TV Spot - Prep & Plate (1023055).webm",
         credit="U.S. Navy video by Petty Officer 2nd Class Chance Hanson, AFN Naples (via DVIDS / Wikimedia Commons)",
         title="AFN Naples TV Spot \u2013 Prep & Plate", brand="AFN Naples (U.S. Navy)",
         product_category="nutrition", campaign="us_gov_info",
         notes="U.S. Navy video (DVIDS), U.S. federal government work, public domain. " + DVIDS_DISCLAIMER
               + " Content unaltered apart from transcoding. Service members appear; no endorsement implied."),
    Item(key="nasa_spot_the_station", kind="nasa", ref="jsc2016m00112_Spot_the_Station_mp4",
         title="Spot the Station", brand="NASA", product_category="science_outreach", campaign="us_gov_info",
         notes=NASA_NOTE),
    Item(key="blender_sintel_trailer", kind="commons_video", ref="File:Sintel trailer-1080p.ogv",
         title="Sintel \u2013 trailer", brand="Blender Foundation", product_category="film", campaign="blender",
         attribution="\u00a9 copyright Blender Foundation | www.sintel.org",
         notes="CC BY 3.0 (Durian Open Movie project). Transcoded and downscaled to 1280 px; otherwise unaltered."),
    Item(key="blender_tears_of_steel_clip1", kind="blender_remote",
         ref="https://download.blender.org/demo/movies/ToS/tears_of_steel_720p.mov",
         title="Tears of Steel \u2013 excerpt 1 (bridge dialogue, 0:22.5\u20130:42.0)", brand="Blender Foundation",
         product_category="film", campaign="blender", start=22.5, duration=19.5,
         attribution="(CC) Blender Foundation | mango.blender.org", notes=TOS_NOTE,
         extra={"srt": "https://download.blender.org/demo/movies/ToS/subtitles/TOS-en.srt",
                "page": "https://mango.blender.org/"}),
    Item(key="blender_tears_of_steel_clip2", kind="blender_remote",
         ref="https://download.blender.org/demo/movies/ToS/tears_of_steel_720p.mov",
         title="Tears of Steel \u2013 excerpt 2 (memory overwrite, 4:51.5\u20135:09.5)",
         brand="Blender Foundation", product_category="film", campaign="blender", start=291.5, duration=18.0,
         attribution="(CC) Blender Foundation | mango.blender.org", notes=TOS_NOTE,
         extra={"srt": "https://download.blender.org/demo/movies/ToS/subtitles/TOS-en.srt",
                "page": "https://mango.blender.org/"}),
    Item(key="blender_coffee_run_excerpt", kind="commons_video",
         ref="File:Coffee Run - Blender Open Movie-full movie.webm",
         title="Coffee Run \u2013 excerpt (0:02\u20130:27, title and chase)", brand="Blender Foundation",
         product_category="film", campaign="blender", start=2.0, duration=25.0,
         attribution="(CC) Blender Foundation | studio.blender.org",
         notes="CC BY 4.0. Excerpt (0:02-0:27) of the short film, transcoded and downscaled to 1280 px."),
]

# Contra Labs fictional brands, in dataset order: brand -> (product_category, campaign)
CONTRA_BRANDS: list[tuple[str, str, str]] = [
    ("Atlas & Oak", "fashion", "contra_fashion"),
    ("Aurelia", "jewelry", "contra_fashion"),
    ("Avenor", "personal_care", "contra_beauty"),
    ("Brightwater", "beverages", "contra_wellness"),
    ("Brill", "kids", "contra_home"),
    ("Cairn", "outdoor", "contra_outdoor"),
    ("Camp Ivy", "pets", "contra_outdoor"),
    ("Cove", "beverages", "contra_wellness"),
    ("Dewpoint", "skincare", "contra_beauty"),
    ("Flowstate", "fitness", "contra_wellness"),
    ("Grove", "pets", "contra_outdoor"),
    ("Grove Press", "food", "contra_wellness"),
    ("Halcyon", "wellness", "contra_wellness"),
    ("Halo", "skincare", "contra_beauty"),
    ("Hollis", "footwear", "contra_fashion"),
    ("Horizon", "watches", "contra_fashion"),
    ("Juniper", "fashion", "contra_fashion"),
    ("Kiln & Co", "homeware", "contra_home"),
    ("Little Sprout", "baby", "contra_home"),
    ("Loomcraft", "bedding", "contra_home"),
    ("Looming", "home_textiles", "contra_home"),
    ("Lum\u00e8", "skincare", "contra_beauty"),
    ("Marisol", "skincare", "contra_beauty"),
    ("Meridian", "footwear", "contra_fashion"),
    ("Nord Audio", "audio", "contra_outdoor"),
    ("Northwind", "outdoor", "contra_outdoor"),
    ("Pipsqueak", "baby", "contra_home"),
    ("Pixel Forge", "computer_accessories", "contra_outdoor"),
    ("Rooted", "supplements", "contra_wellness"),
    ("Sable", "cosmetics", "contra_beauty"),
    ("Switchback", "outdoor", "contra_outdoor"),
    ("Terra Nova", "food", "contra_wellness"),
    ("Torsten", "leather_goods", "contra_fashion"),
    ("Vitalis", "supplements", "contra_wellness"),
    ("Waggle", "pets", "contra_outdoor"),
]
CONTRA_CREDIT = "Contra Labs \u2013 Ad Creative Design Dataset (Preview), CC BY 4.0"
# Fictional names (per Contra Labs) that coincide with real, unrelated marks in some class.
CONTRA_NAME_COLLISIONS = {
    "Grove": "Grove Collaborative (household goods)",
    "Grove Press": "Grove Press (book publisher)",
    "Halo": "several marks (e.g. Halo Top, Halo video games, Halo dog collars)",
    "Horizon": "Horizon Organic (dairy) and others",
    "Juniper": "Juniper Networks",
    "Lum\u00e8": "Lume (deodorant)",
    "Nord Audio": "Nord (keyboards), NordVPN",
    "Northwind": "Northwind Traders (Microsoft sample brand)",
    "Terra Nova": "Terra Nova Equipment (outdoor tents)",
    "Vitalis": "Vitalis (men's hair tonic)",
    "Meridian": "Meridian Audio",
    "Cove": "Cove (home security)",
    "Waggle": "Waggle (pet monitoring)",
}

# Contra archetype -> core_message_appeal, ONLY where the mapping is unambiguous.
#   Promotional / Offer (no modifier, or Seasonal) -> value_price
#   Promotional / Offer + Urgency                 -> skipped (value_price vs urgency_scarcity is ambiguous)
#   Lifestyle / In-Use                             -> aspirational_lifestyle
#   Feature Callout                                -> functional_benefit
#   Social Proof                                   -> social_proof
#   Hero Launch                                    -> skipped (no single appeal implied)
CONTRA_APPEAL = {
    "Promotional / Offer": "value_price",
    "Lifestyle / In-Use": "aspirational_lifestyle",
    "Feature Callout": "functional_benefit",
    "Social Proof": "social_proof",
}
CONTRA_SKIP_MODIFIERS = {"Promotional / Offer": {"Urgency"}}

WPA_NOTE = ("Library of Congress rights advisory: \"No known restrictions on publication.\" WPA Federal Art "
            "Project poster (U.S. federal work, 1936-1941). Shown as a historical example.")
PRE1931 = ("Public domain in the U.S. (published before 1931). Trademarks shown belong to their owners, if any; "
           "shown as a historical example; no endorsement implied.")
UNSPLASH_NOTE = ("CC0 1.0: published on Unsplash before June 2017 (CC0 era), archived copy on Wikimedia Commons. "
                 "No model release; no endorsement implied. Unbranded lifestyle photo used as an "
                 "organic-social style creative.")

IMAGES: list[Item] = [
    *[Item(key="contra_" + re.sub(r"[^a-z0-9]+", "_", b.lower().replace("\u00e8", "e")).strip("_"),
           kind="contra", ref=b, title=f"{b} \u2013 square social ad", brand=b, product_category=c, campaign=cmp,
           attribution=CONTRA_CREDIT) for b, c, cmp in CONTRA_BRANDS],
    Item(key="loc_wpa_see_america_national_parks", kind="loc", ref="98518589",
         title="See America. Visit the national parks (WPA poster, Harry Herzog)",
         brand="See America (WPA Federal Art Project)", product_category="travel", campaign="wpa_posters",
         notes=WPA_NOTE),
    Item(key="loc_wpa_see_america_montana", kind="loc", ref="96503136",
         title="See America. Welcome to Montana (WPA poster, Martin Weitzman)",
         brand="See America (WPA Federal Art Project)", product_category="travel", campaign="wpa_posters",
         notes=WPA_NOTE),
    Item(key="loc_wpa_texas_steer", kind="loc", ref="98507716",
         title="Try our delicious Texas steer sandwich, then see the rip roaring comedy \"A Texas steer\" (WPA poster)",
         brand="Federal Theatre Project", product_category="theatre", campaign="wpa_posters", notes=WPA_NOTE),
    Item(key="commons_maxwell_briscoe_1910", kind="commons_image", ref="File:Maxwell-Briscoe Motor ad 1910.jpg",
         credit="New-York Tribune, 9 October 1910 (via Wikimedia Commons)",
         title="Maxwell-Briscoe Motor newspaper ad (New-York Tribune, 1910)", brand="Maxwell-Briscoe",
         product_category="automotive", campaign="early_auto", print_kind="print", notes=PRE1931),
    Item(key="commons_columbia_1903", kind="commons_image", ref="File:Columbia1903ElectricGasCenturyMagAd.jpg",
         credit="Columbia Automobile Company, Century Magazine 1903 (via Wikimedia Commons)",
         title="Columbia electric and gasoline automobiles ad (Century Magazine, 1903)",
         brand="Columbia Automobile Company", product_category="automotive", campaign="early_auto",
         print_kind="print", notes=PRE1931),
    Item(key="commons_lafayette_1921", kind="commons_image", ref="File:July21LaFayette4Door.jpg",
         credit="National Geographic Magazine, July 1921 (via Wikimedia Commons)",
         title="LaFayette Model 134 Four Door Coupe ad (National Geographic, July 1921)", brand="LaFayette",
         product_category="automotive", campaign="early_auto", print_kind="print", notes=PRE1931),
    Item(key="commons_creo_dipt_1922", kind="commons_image", ref="File:Creo-Dipt Improved.JPG",
         credit="Creo-Dipt Company, c. 1922 (via Wikimedia Commons)",
         title="Creo-Dipt stained shingles ad (c. 1922)", brand="Creo-Dipt", product_category="building_materials",
         campaign="vintage_print", print_kind="print", notes=PRE1931),
    Item(key="commons_nara_soil_erosion", kind="commons_image", ref="File:Soil erosion advertisement - NARA - 286160.jpg",
         credit="U.S. National Archives and Records Administration (NAID 286160)",
         title="Soil erosion advertisement (c. 1935, U.S. National Archives 286160)",
         brand="USDA Soil Conservation Service", product_category="conservation", campaign="vintage_print",
         print_kind="print",
         notes="U.S. federal government work (USDA Soil Conservation Service, Missouri State Office) via the U.S. "
               "National Archives (NAID 286160); public domain. No endorsement implied."),
    Item(key="aic_cycle_michael", kind="aic", ref="67203",
         title="Cycle Michael (Henri de Toulouse-Lautrec, 1896)", brand="Cycle Michael",
         product_category="bicycles", campaign="vintage_print",
         notes="Art Institute of Chicago: artwork in the public domain; AIC releases public-domain images under "
               "CC0. Depicts historical persons (cyclist Jimmy Michael and his trainer), long deceased."),
    Item(key="aic_jc_boldoot_eau_de_cologne", kind="aic", ref="16876",
         title="J.C. Boldoot Eau de Cologne: Parfumerie Amsterdam (Privat-Livemont, c. 1899)", brand="J.C. Boldoot",
         product_category="fragrance", campaign="vintage_print",
         notes="Art Institute of Chicago: artwork in the public domain; AIC releases public-domain images under "
               "CC0. The Boldoot name belongs to its owner; shown as a historical example; no endorsement implied."),
    Item(key="unsplash_confident_eye_contact", kind="commons_image", ref="File:Confident Eye Contact (Unsplash).jpg",
         credit="Photo: Tanja Heffner / Unsplash (CC0)",
         title="Confident Eye Contact (Tanja Heffner, 2016)", brand="Unbranded (stock photo)",
         product_category="lifestyle", campaign="cc0_photos", notes=UNSPLASH_NOTE),
    Item(key="unsplash_black_coffee_cup", kind="commons_image", ref="File:Black coffee cup (Unsplash).jpg",
         credit="Photo: Ross Parmly / Unsplash (CC0)",
         title="Black coffee cup (Ross Parmly, 2015)", brand="Unbranded (stock photo)", product_category="coffee",
         campaign="cc0_photos", notes=UNSPLASH_NOTE),
    Item(key="unsplash_person_holding_to_go_coffee", kind="commons_image",
         ref="File:Person holding to-go coffee (Unsplash).jpg",
         credit="Photo: Karen Cant\u00fa Q / Unsplash (CC0)",
         title="Person holding to-go coffee (Karen Cant\u00fa Q, 2017)", brand="Unbranded (stock photo)",
         product_category="coffee", campaign="cc0_photos", notes=UNSPLASH_NOTE),
]

# ---------------------------------------------------------------------------------------------
# Second batch (Nov 2026): appended after the first 77 so their ids (CR-0001..CR-0077) never move.
# The Contra Labs dataset has 35 rows in its only revision (all used above), so the image half of this batch comes
# from Wikimedia Commons, the Art Institute of Chicago and the Library of Congress instead (no dataset labels).
# ---------------------------------------------------------------------------------------------
PRELINGER_2 = [
    # ia id, title, brand, category, campaign, notes
    ("kodak_instamatic", "Kodak Instamatic Commercial", "Kodak", "cameras", "prelinger_misc", "Kodak is a live trademark."),
    ("409_bathroom_cleaner", "409 Bathroom Cleaner Commercial", "Formula 409", "household", "prelinger_home",
     "Formula 409 is a live trademark."),
    ("ponds_angel_skin", "Pond's Angel Skin Creme Commercial", "Pond's", "beauty", "prelinger_misc",
     "Pond's is a live trademark."),
    ("NorelcoSpeed", "Norelco Speedshaver Commercial", "Norelco", "personal_care", "prelinger_misc",
     "Norelco is a live trademark."),
    ("sanka_coffee", "Sanka Coffee Commercial", "Sanka", "coffee", "prelinger_food", "Sanka is a live trademark."),
    ("Joy_2", "Joy Dishwashing Liquid Commercial", "Joy", "household", "prelinger_home", "Joy is a live trademark."),
    ("tide", "Tide Commercial", "Tide", "laundry", "prelinger_home", "Tide is a live trademark of Procter & Gamble."),
    ("BaggiesFoodW", "Baggies Food Wrap Commercial", "Baggies", "household", "prelinger_home",
     "Baggies is a live trademark."),
    ("us_steel", "US Steel Commercial #1", "U.S. Steel", "industrial", "prelinger_misc", "U.S. Steel is a live trademark."),
    ("OzonHairspra", "Ozon Hairspray Commercial", "Ozon", "beauty", "prelinger_misc", ""),
]
ADDITIONS: list[Item] = [
    *[Item(key=f"prelinger_{i}", kind="prelinger", ref=i, title=t, brand=b, product_category=c, campaign=cmp,
           notes=n) for i, t, b, c, cmp, n in PRELINGER_2],
    Item(key="commons_stearns_bicycle_1896", kind="commons_image",
         ref="File:Ride a Stearns and be content, bicycle advertising poster, 1896.jpg",
         credit="E. C. Stearns & Co., 1896 (J. Ottmann Lith. Co.; via Wikimedia Commons)",
         title="Ride a Stearns and be content (bicycle poster, 1896)", brand="Stearns", product_category="bicycles",
         campaign="vintage_print", notes=PRE1931),
    Item(key="commons_kelloggs_corn_flakes_1910", kind="commons_image",
         ref="File:AdvertisementKelloggsToastedCornFlakesMotherGuess1910.jpg",
         credit="Life magazine, 21 July 1910 (via Wikimedia Commons)",
         title="Kellogg's Toasted Corn Flakes ad (Life, 1910)", brand="Kellogg's", product_category="food",
         campaign="vintage_print", print_kind="print", notes=PRE1931 + " Kellogg's is a live trademark."),
    Item(key="commons_eureka_vacuum_1922", kind="commons_image", ref="File:1922 Eureka vacuum newspaper ad.png",
         credit="Eureka Vacuum Cleaner Company, newspaper ad, 1922 (via Wikimedia Commons)",
         title="Eureka vacuum cleaner newspaper ad (1922, 10-day free trial)", brand="Eureka",
         product_category="home_appliances", campaign="vintage_print", print_kind="print", notes=PRE1931),
    Item(key="commons_burroughs_adding_machines_1914", kind="commons_image",
         ref="File:Burrough's Adding Machines, 1914.jpg",
         credit="Burroughs Adding Machine Co., 1914 (via Wikimedia Commons)",
         title="Burroughs Adding Machines ad (1914)", brand="Burroughs", product_category="office_equipment",
         campaign="vintage_print", print_kind="print", notes=PRE1931),
    Item(key="commons_book_of_etiquette_chicken_salad", kind="commons_image",
         ref="File:Again She Orders A Chicken Salad Please.jpg",
         credit="Nelson Doubleday, Inc. (copy by Lillian Eichler), 1920s (via Wikimedia Commons)",
         title="\"Again she orders... a chicken salad, please\" (Book of Etiquette ad, 1920s)",
         brand="Book of Etiquette (Nelson Doubleday)", product_category="books", campaign="vintage_print",
         print_kind="print", notes=PRE1931),
    Item(key="commons_ds_cook_millers_1925", kind="commons_image", ref="File:Advertisement for D. S. Cook & Co, Millers.jpg",
         credit="D. S. Cook & Co., Basil, Ohio, February 1925 (via Wikimedia Commons)",
         title="D. S. Cook & Co. millers ad (1925)", brand="D. S. Cook & Co.", product_category="food",
         campaign="vintage_print", print_kind="print", notes=PRE1931),
    Item(key="commons_clarks_ont_trade_card", kind="commons_image",
         ref="File:Clark's O.N.T. spool cotton trade card, 1875-1900.jpg",
         credit="Clark Thread Co., trade card, 1875-1900 (via Wikimedia Commons)",
         title="Clark's O.N.T. spool cotton trade card (1875-1900)", brand="Clark's O.N.T.",
         product_category="sewing_supplies", campaign="vintage_print", notes=PRE1931),
    Item(key="aic_lartisan_moderne", kind="aic", ref="13602",
         title="L'Artisan Moderne (Henri de Toulouse-Lautrec, 1896)", brand="L'Artisan Moderne",
         product_category="home_furnishings", campaign="vintage_print",
         notes="Art Institute of Chicago: artwork in the public domain; AIC releases public-domain images under CC0."),
    Item(key="aic_la_revue_blanche", kind="aic", ref="13606",
         title="La Revue blanche (Henri de Toulouse-Lautrec, 1895)", brand="La Revue blanche",
         product_category="magazines", campaign="vintage_print",
         notes="Art Institute of Chicago: artwork in the public domain; AIC releases public-domain images under CC0. "
               "Depicts a historical person (Misia Natanson), long deceased."),
    Item(key="loc_wpa_grand_canyon", kind="loc", ref="2007676131",
         title="Grand Canyon National Park, a free government service (WPA poster, c. 1938)",
         brand="See America (WPA Federal Art Project)", product_category="travel", campaign="wpa_posters",
         notes=WPA_NOTE),
    Item(key="loc_wpa_brookfield_zoo_l", kind="loc", ref="95514304",
         title="Visit the Brookfield Zoo by the \"L\" (WPA poster)", brand="Brookfield Zoo / Chicago \"L\" (WPA)",
         product_category="leisure", campaign="wpa_posters", notes=WPA_NOTE),
    Item(key="loc_wpa_sea_cliff_worlds_fair", kind="loc", ref="96525136",
         title="When attending the World's Fair, visit beautiful Sea Cliff (WPA poster, 1938-39)",
         brand="Sea Cliff, Long Island (WPA)", product_category="travel", campaign="wpa_posters", notes=WPA_NOTE),
    Item(key="commons_monarch_visible_typewriter_1910", kind="commons_image", ref="File:Monarch Visible Typewriter.jpg",
         credit="Monarch Typewriter Company, 1910 (via Wikimedia Commons)",
         title="Monarch Visible Typewriter No. 2 ad (1910)", brand="Monarch Typewriter", product_category="office_equipment",
         campaign="vintage_print", print_kind="print", notes=PRE1931),
    Item(key="commons_olivetti_m1_1912", kind="commons_image", ref="File:Teodoro Wolf Ferrari - Affiche Olivetti M1 (1912).jpg",
         credit="Teodoro Wolf Ferrari for Olivetti, 1912 (via Wikimedia Commons)",
         title="Olivetti M1 typewriter poster (Teodoro Wolf Ferrari, 1912)", brand="Olivetti",
         product_category="office_equipment", campaign="vintage_print",
         notes="Public domain per the Wikimedia Commons file's own license field (poster published 1912). "
               "Olivetti is a live trademark; shown as a historical example; no endorsement implied."),
    Item(key="loc_wpa_discover_puerto_rico", kind="loc", ref="98518614",
         title="Discover Puerto Rico U.S.A. Where the Americas meet (WPA poster)", brand="Puerto Rico (WPA)",
         product_category="travel", campaign="wpa_posters", notes=WPA_NOTE),
    Item(key="loc_wpa_story_hour", kind="loc", ref="98513545",
         title="A trip around the world at story hour time (WPA library poster)", brand="WPA library center",
         product_category="libraries", campaign="wpa_posters", notes=WPA_NOTE),
]

# Third batch (CR-0104 onward): modern vertical social creatives. Openly licensed modern vertical *ads* barely exist,
# so these are free-licence stock clips (Mixkit Stock Video Free License, each item page's own license field checked)
# with a free-licence music bed (Mixkit Stock Music Free License) mixed in, because the clips ship silent and social
# video plays with sound; plus CC0 product photos from the WordPress Photo Directory (licence checked via Openverse).
# No text, logo or brand is added: they are unbranded stock, assembled as a social video would be. Screened out:
# Mixkit "Restricted"-licence items (e.g. the chroma-key phone, 36801), alcohol (champagne, red wine), clips with
# children, a dance clip in front of real cereal boxes (42324: brand and character IP), clips whose page offers no 720p file (101071, 101307, 101545), StockSnap (its CDN refuses scripted downloads), Pexels / Pixabay pages (they refuse scripted access;
# their APIs need a key), and photos showing real brand marks (YSL lipsticks, a branded headphone, labelled cosmetics).
MIXKIT_NOTE = ("Mixkit Stock Video Free License (free for commercial and personal use, no attribution required; "
               "the clip may not be resold or redistributed as stock). People shown are stock models; no endorsement "
               "implied. Unbranded: no brand, logo or text added.")


def _mx(key, ref, slug, title, category, campaign, music, tag, fmt="story_vertical", start=None, duration=None):
    """A Mixkit vertical clip plus a Mixkit music bed (track id + the listing tag its licence is read from)."""
    return Item(key=key, kind="mixkit_video", ref=ref, title=title, brand="Unbranded (stock video)",
                product_category=category, campaign=campaign, start=start, duration=duration, notes=MIXKIT_NOTE,
                extra={"slug": slug, "music": music, "music_tag": tag, "format": fmt})


def _wp(key, ref, landing, title, category, fmt=None):
    """A CC0 WordPress Photo Directory image (Openverse id, landing page)."""
    return Item(key=key, kind="wp_image", ref=ref, title=title, brand="Unbranded (stock photo)",
                product_category=category, campaign="social_photos", print_kind="feed",
                credit="WordPress Photo Directory contributor (CC0)",
                notes="CC0 1.0 per the WordPress Photo Directory (license checked via the Openverse catalogue). "
                      "Unbranded product photo; no endorsement implied.",
                extra={"landing": landing, "format": fmt})


MODERN: list[Item] = [
    _mx("mixkit_skincare_robe", "51187", "a-young-woman-with-a-towel-robe-applying-skincare-product",
        "Skincare routine in a towel robe (vertical)", "skincare", "social_beauty", "27", "electronic"),
    _mx("mixkit_face_cream", "51185", "a-young-woman-delicately-applies-a-beauty-face-cream-to",
        "Applying a face cream (vertical)", "skincare", "social_beauty", "253", "electronic", fmt="reels_vertical"),
    _mx("mixkit_jewelry_pose", "50782", "a-woman-using-jewelry-on-her-hand-and-face-posing",
        "Jewelry close-up, posing (vertical)", "jewelry", "social_beauty", "143", "electronic"),
    _mx("mixkit_white_outfit_red", "52272", "a-young-beautiful-model-wearing-a-white-outfit-strikes-stylish",
        "White outfit on a red backdrop (vertical)", "fashion", "social_beauty", "228", "pop", fmt="reels_vertical"),
    _mx("mixkit_ramen_selfie", "51252", "a-young-woman-playfuly-poses-to-the-mobile-camera-eating",
        "Ramen, posing to the phone camera (vertical)", "food", "social_food", "158", "pop", fmt="tiktok_vertical"),
    _mx("mixkit_chemex_coffee", "100343", "pouring-coffee-grounds-into-a-chemex-filter",
        "Pour-over coffee in a Chemex (vertical)", "coffee", "social_food", "1168", "electronic"),
    _mx("mixkit_squats_dumbbells", "52082", "a-muscular-shirtless-young-man-doing-squats-and-lifting-dumbbells",
        "Squats with dumbbells (vertical)", "fitness", "social_active", "757", "funk", fmt="reels_vertical"),
    _mx("mixkit_treadmill_couple", "1321", "a-healthy-couple-running-on-a-treadmill",
        "A couple running on treadmills (vertical)", "fitness", "social_active", "103", "electronic"),
    _mx("mixkit_headphones_dance", "51771", "young-man-with-headphones-dancing-on-blue-background",
        "Dancing in headphones on mint blue (vertical)", "audio", "social_active", "719", "electronic",
        fmt="tiktok_vertical"),
    _mx("mixkit_tablet_drawing", "44741", "young-woman-drawing-on-a-tablet-with-a-stylus",
        "Drawing on a tablet with a stylus (vertical)", "electronics", "social_active", "175", "electronic"),
    _mx("mixkit_vr_glasses", "51200", "vertical-video-with-a-woman-with-futuristic-vr-glasses-moving",
        "Futuristic VR glasses (vertical)", "electronics", "social_active", "395", "electronic",
        fmt="reels_vertical"),
    _mx("mixkit_wedding_dress_store", "51228", "a-young-woman-browse-trough-the-wedding-dresses-at-the",
        "Browsing wedding dresses in a store (vertical)", "fashion", "social_beauty", "1087", "pop"),
    _mx("mixkit_holiday_gifts", "100606", "a-collection-of-gifts-beautifully-wrapped-with-colorful-papers-and",
        "Wrapped gifts and blinking lights (vertical)", "gifts", "social_lifestyle", "911", "funk"),
    _wp("wp_water_bottle_headphones", "3eeb2bb7-ade7-48a5-945e-b127afdb77f6",
        "https://wordpress.org/photos/photo/42765c12eb/", "Water bottle with headphones", "fitness"),
    _wp("wp_ice_cream_bar", "7115e8ca-fcf2-45f9-82f2-e8f9edeee620",
        "https://wordpress.org/photos/photo/2626a22ba1/", "Orange ice cream bar on a road trip", "confectionery"),
    _wp("wp_smart_watch", "82606e6e-12fa-44f9-b2a0-bac98c9f0240",
        "https://wordpress.org/photos/photo/650654910c/", "Smart watch on a wooden shelf", "watches"),
    _wp("wp_perfume_bottle", "bf046c70-bc02-431b-955f-44aaad1a52e0",
        "https://wordpress.org/photos/photo/7936ae1623/", "Perfume bottle on a quilted bed", "fragrance"),
    _wp("wp_cappuccino_glass", "ec4d9792-0fbd-4cee-ae32-4c0b949de5b8",
        "https://wordpress.org/photos/photo/493697dce2/", "Cappuccino in a tea glass", "coffee"),
    _wp("wp_homemade_pizza", "adf9c44c-76fd-4596-83fa-b3054e69d5cb",
        "https://wordpress.org/photos/photo/53769fc610/", "Homemade mushroom pizza", "food"),
]

CATALOG: list[Item] = VIDEOS + IMAGES + ADDITIONS + MODERN
VIDEO_KINDS = {"prelinger", "commons_video", "nasa", "blender_remote", "mixkit_video"}


# =============================================================================================
# HTTP + cache helpers
# =============================================================================================
# Hosts the fetcher may contact: the creatives' original sources and their download CDNs (suffix match, so
# "archive.org" also allows "ia800300.us.archive.org"). A URL to any other host, from the catalog, an upstream API
# response or a redirect, is refused rather than followed.
ALLOWED_HOST_SUFFIXES = (
    "archive.org", "wikimedia.org", "wikipedia.org", "nasa.gov", "artic.edu", "loc.gov", "huggingface.co", "hf.co",
    "w.org", "wordpress.org", "mixkit.co", "blender.org", "openverse.org",
)


class UnapprovedHost(RuntimeError):
    """A download URL points at a host that is not one of the creatives' known sources."""


def check_host(url: str) -> str:
    """Return the URL if its host is an allowed source host (https or http); raise UnapprovedHost otherwise."""
    from urllib.parse import urlparse
    u = urlparse(str(url))
    host = (u.hostname or "").lower()
    if u.scheme not in ("https", "http") or not host or not any(
            host == h or host.endswith("." + h) for h in ALLOWED_HOST_SUFFIXES):
        raise UnapprovedHost(f"refusing to fetch from {host or url!r}: not a known creative source "
                             f"(allowed: {', '.join(ALLOWED_HOST_SUFFIXES)})")
    return url


class Fetcher:
    def __init__(self, cache: Path, refresh_meta: bool = False):
        self.cache = cache
        self.raw = cache / "raw"
        self.meta = cache / "meta"
        self.raw.mkdir(parents=True, exist_ok=True)
        self.meta.mkdir(parents=True, exist_ok=True)
        self.refresh_meta = refresh_meta
        self._client: Optional[httpx.Client] = None

    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(headers={"User-Agent": USER_AGENT, "AIC-User-Agent": USER_AGENT},
                                        timeout=httpx.Timeout(60.0, read=300.0), follow_redirects=True)
        return self._client

    def get(self, url: str, **kw) -> httpx.Response:
        last: Optional[Exception] = None
        check_host(url)
        for attempt in range(4):
            try:
                r = self.client.get(url, **kw)
                check_host(r.url)  # after redirects
                if r.status_code in (429, 500, 502, 503, 504):
                    raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                r.raise_for_status()
                return r
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                last = e
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (400, 401, 403, 404):
                    break
                time.sleep(2 ** attempt)
        raise RuntimeError(f"GET {url} failed: {last}")

    def json(self, url: str, **kw) -> Any:
        return self.get(url, **kw).json()

    def cached_meta(self, key: str, fn: Callable[[], dict]) -> dict:
        p = self.meta / f"{key}.json"
        if p.exists() and not self.refresh_meta:
            return json.loads(p.read_text())
        meta = fn()
        p.write_text(json.dumps(meta, indent=1, sort_keys=True, ensure_ascii=False))
        return meta

    def download(self, url: str, name: str) -> Path:
        dest = self.raw / name
        if dest.exists() and dest.stat().st_size > 0:
            return dest
        part = dest.with_suffix(dest.suffix + ".part")
        log.info("download %s", url)
        check_host(url)
        for attempt in range(4):
            try:
                with self.client.stream("GET", url) as r:
                    check_host(r.url)  # after redirects
                    r.raise_for_status()
                    with open(part, "wb") as fh:
                        for chunk in r.iter_bytes(1 << 20):
                            fh.write(chunk)
                part.rename(dest)
                return dest
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (401, 403, 404):
                    raise RuntimeError(f"download {url} failed: {e}") from e
                log.warning("download retry %s: %s", url, e)
                time.sleep(2 ** attempt)
        raise RuntimeError(f"download {url} failed")


def _strip_html(s: Optional[str]) -> str:
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s).strip()


# =============================================================================================
# Source metadata + license verification
# =============================================================================================
def commons_meta(f: Fetcher, title: str) -> dict:
    """Wikimedia Commons file info; the license comes from the file page's own extmetadata."""
    d = f.json("https://commons.wikimedia.org/w/api.php", params={
        "action": "query", "titles": title, "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata",
        "format": "json", "formatversion": "2"})
    page = d["query"]["pages"][0]
    if "imageinfo" not in page:
        raise RuntimeError(f"Commons file not found: {title}")
    ii = page["imageinfo"][0]
    em = {k: _strip_html(str(v.get("value") or "")) for k, v in ii.get("extmetadata", {}).items()}
    short = em.get("LicenseShortName", "")
    code = em.get("License", "").lower()
    if code.startswith("pd") or short.lower().startswith("public domain"):
        lic = "Public Domain"
    elif code == "cc0" or short.upper() == "CC0":
        lic = "CC0 1.0"
    elif code in ("cc-by-3.0", "cc-by-4.0"):
        lic = "CC BY " + code.split("-")[-1]
    else:
        raise LicenseError(f"{title}: license {short!r} ({code!r}) not in the allowed set")
    return {
        "source_url": ii["descriptionurl"], "download_url": ii["url"].split("?")[0], "license": lic,
        "license_url": em.get("LicenseUrl") or LICENSE_URLS[lic], "license_field": f"{short} ({code})",
        "artist": em.get("Artist", ""), "credit": em.get("Credit", "")[:300], "date": em.get("DateTimeOriginal", ""),
        "description": em.get("ImageDescription", "")[:400], "mime": ii.get("mime"),
        "width": ii.get("width"), "height": ii.get("height"), "source_duration_s": ii.get("duration"),
    }


_PRELINGER_ROWS: Optional[dict] = None


def prelinger_meta(f: Fetcher, ia_id: str) -> dict:
    """HF mirror metadata (pinned revision) cross-checked against the Internet Archive item's licenseurl."""
    global _PRELINGER_ROWS
    if _PRELINGER_ROWS is None:
        p = f.download(f"https://huggingface.co/datasets/{PRELINGER_REPO}/resolve/{PRELINGER_REV}/data/metadata.jsonl",
                       f"prelinger_metadata_{PRELINGER_REV[:8]}.jsonl")
        _PRELINGER_ROWS = {}
        for line in p.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                _PRELINGER_ROWS[r["identifier"]] = r
    row = _PRELINGER_ROWS.get(ia_id)
    if row is None:
        raise RuntimeError(f"{ia_id} not in {PRELINGER_REPO}")
    ia = f.json(f"https://archive.org/metadata/{ia_id}/metadata").get("result", {})
    lic_url = (ia.get("licenseurl") or row.get("licenseurl") or "").lower()
    if "publicdomain" in lic_url:
        lic = "Public Domain"
    elif "/licenses/by/" in lic_url:
        lic = "CC BY " + re.search(r"/by/([0-9.]+)", lic_url).group(1)
    else:
        raise LicenseError(f"{ia_id}: license {lic_url!r} not public domain / CC BY")
    if str(row.get("sound", "")).lower() not in ("sound", "sd"):
        raise LicenseError(f"{ia_id}: catalogued as {row.get('sound')!r}, need sound")
    return {
        "source_url": f"https://archive.org/details/{ia_id}",
        "download_url": f"https://huggingface.co/datasets/{PRELINGER_REPO}/resolve/{PRELINGER_REV}/data/{ia_id}.mp4",
        "fallback_url": f"https://archive.org/download/{ia_id}/{ia_id}.mp4",
        "license": lic, "license_url": ia.get("licenseurl") or row.get("licenseurl"),
        "license_field": f"archive.org licenseurl={ia.get('licenseurl')}; HF license_type={row.get('license_type')}",
        "ia_title": ia.get("title") or row.get("title"),
        "description": "" if re.match(r"^\d{4}\s+PA\d+", row.get("description") or "")
        else _strip_html(row.get("description"))[:400],
        "date": row.get("date") or row.get("production_date") or "", "creator": row.get("creator") or "",
    }


def nasa_meta(f: Fetcher, nasa_id: str) -> dict:
    data = f.json("https://images-api.nasa.gov/search", params={"nasa_id": nasa_id})["collection"]["items"][0]["data"][0]
    hrefs = [i["href"].replace("http://", "https://") for i in
             f.json(f"https://images-api.nasa.gov/asset/{nasa_id}")["collection"]["items"]]
    orig = next(h for h in hrefs if h.endswith("~orig.mp4"))
    srt = next((h for h in hrefs if h.endswith(".srt")), None)
    return {
        "source_url": f"https://images.nasa.gov/details/{nasa_id}", "download_url": quote(orig, safe=":/~"),
        "captions_url": srt, "license": "Public Domain", "license_url": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
        "license_field": "NASA Images and Media Usage Guidelines (not copyrighted; no endorsement)",
        "description": data.get("description", "")[:400], "date": data.get("date_created", ""),
        "center": data.get("center", ""), "nasa_title": data.get("title", ""),
    }


def loc_meta(f: Fetcher, loc_id: str) -> dict:
    d = f.json(f"https://www.loc.gov/item/{loc_id}/", params={"fo": "json"})
    item = d["item"]
    rights = item.get("rights_advisory") or item.get("rights") or ""
    rights = " ".join(rights) if isinstance(rights, list) else rights
    if "no known restrictions" not in rights.lower():
        raise LicenseError(f"LoC {loc_id}: rights advisory {rights!r}")
    files = d["resources"][0]["files"][0]
    jpgs = [x for x in files if x.get("mimetype") == "image/jpeg"]
    best = max(jpgs, key=lambda x: (x.get("width") or 0))
    return {
        "source_url": f"https://www.loc.gov/item/{loc_id}/", "download_url": best["url"],
        "license": "Public Domain", "license_url": "https://www.loc.gov/rr/print/res/rights.html",
        "license_field": f"LoC rights_advisory: {rights}", "loc_title": item.get("title", ""),
        "creator": "; ".join(item.get("contributor_names", []) or []), "date": item.get("date", ""),
    }


def aic_meta(f: Fetcher, aic_id: str) -> dict:
    d = f.json(f"https://api.artic.edu/api/v1/artworks/{aic_id}",
               params={"fields": "id,is_public_domain,title,artist_display,image_id,date_display,thumbnail"})["data"]
    if not d.get("is_public_domain"):
        raise LicenseError(f"AIC {aic_id}: is_public_domain is false")
    # 1686 px wide where the master is that wide (AIC serves 843 px otherwise)
    width = 1686 if ((d.get("thumbnail") or {}).get("width") or 0) >= 1686 else 843
    return {
        "source_url": f"https://www.artic.edu/artworks/{aic_id}",
        "download_url": f"https://www.artic.edu/iiif/2/{d['image_id']}/full/{width},/0/default.jpg",
        "license": "Public Domain", "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
        "license_field": "AIC is_public_domain=true (images released under CC0)",
        "aic_title": d.get("title", ""), "creator": (d.get("artist_display") or "").replace("\n", ", "),
        "date": d.get("date_display", ""),
    }


def contra_meta(f: Fetcher) -> dict:
    info = f.json(f"https://huggingface.co/api/datasets/{CONTRA_REPO}/revision/{CONTRA_REV}")
    lic = (info.get("cardData") or {}).get("license")
    if lic != "cc-by-4.0":
        raise LicenseError(f"{CONTRA_REPO}: card license {lic!r}")
    return {"license": "CC BY 4.0", "license_url": LICENSE_URLS["CC BY 4.0"],
            "license_field": f"HF card license: {lic} (revision {CONTRA_REV[:12]})",
            "source_url": f"https://huggingface.co/datasets/{CONTRA_REPO}",
            "download_url": f"https://huggingface.co/datasets/{CONTRA_REPO}/resolve/{CONTRA_REV}/data.parquet"}


_CONTRA_ROWS: Optional[dict] = None


def contra_rows(f: Fetcher) -> dict:
    global _CONTRA_ROWS
    if _CONTRA_ROWS is None:
        import pyarrow.parquet as pq
        meta = f.cached_meta("contra_dataset", lambda: contra_meta(f))
        p = f.download(meta["download_url"], f"contra_{CONTRA_REV[:8]}.parquet")
        table = pq.read_table(p).to_pylist()
        _CONTRA_ROWS = {r["brand"]: r for r in table}
    return _CONTRA_ROWS


# =============================================================================================
# Media processing
# =============================================================================================
def ffmpeg_exe() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def probe(path: Path) -> dict:
    """Container duration, video size / codec / pixel format / fps and audio codec via PyAV (no decoding)."""
    import av
    with av.open(str(path)) as c:
        v = next((s for s in c.streams if s.type == "video"), None)
        a = next((s for s in c.streams if s.type == "audio"), None)
        dur = c.duration / 1e6 if c.duration else None
        if dur is None and v is not None and v.duration and v.time_base:
            dur = float(v.duration * v.time_base)
        return {
            "duration_s": dur, "width": v.codec_context.width if v else None,
            "height": v.codec_context.height if v else None, "vcodec": v.codec_context.name if v else None,
            "pix_fmt": v.codec_context.format.name if v and v.codec_context.format else None,
            "fps": float(v.average_rate) if v is not None and v.average_rate else None,
            "acodec": a.codec_context.name if a else None,
        }


def audio_rms(path: Path, seconds: float = 20.0) -> float:
    """Mean RMS of the first ``seconds`` of audio (to reject silent tracks)."""
    import av
    import numpy as np
    vals = []
    with av.open(str(path)) as c:
        a = c.streams.audio[0]
        for frame in c.decode(a):
            x = frame.to_ndarray().astype("float32")
            if frame.format.name.startswith("s16"):
                x = x / 32768.0
            vals.append(float(np.sqrt(np.mean(x ** 2))))
            if frame.time is not None and frame.time > seconds:
                break
    return float(sum(vals) / len(vals)) if vals else 0.0


def transcode(src: str, dst: Path, start: Optional[float], duration: Optional[float], src_fps: Optional[float],
              remote: bool = False, src_duration: Optional[float] = None) -> None:
    """H.264 yuv420p + AAC MP4, max 1280 px wide; excerpt [start, start + duration) if given."""
    clip = duration if duration is not None else (src_duration or MAX_VIDEO_S)
    vbudget = VIDEO_SIZE_BUDGET * 8 / clip - AUDIO_BITRATE
    maxrate = int(min(3.0e6, max(0.8e6, vbudget)))
    vf = ["scale='trunc(min(1280,iw)/2)*2':-2:flags=lanczos", "setsar=1"]
    if src_fps and src_fps > 31:
        vf.append("fps=30000/1001")
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if remote:
        cmd += ["-user_agent", USER_AGENT]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", src]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    # single-threaded x264 so a rebuild is bit-identical; CRF 23 capped by the per-clip VBV budget
    cmd += ["-map", "0:v:0", "-map", "0:a:0", "-vf", ",".join(vf),
            "-c:v", "libx264", "-threads", "1", "-preset", "slow",
            "-crf", "23", "-maxrate", str(maxrate), "-bufsize", str(maxrate),
            "-pix_fmt", "yuv420p", "-profile:v", "high",
            "-c:a", "aac", "-b:a", str(AUDIO_BITRATE), "-ac", "2", "-ar", "48000",
            "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart",
            "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact", str(dst) + ".tmp.mp4"]
    log.info("transcode %s -> %s", src if not remote else src.rsplit("/", 1)[-1], dst.name)
    r = subprocess.run(cmd, capture_output=True, text=True)
    tmp = Path(str(dst) + ".tmp.mp4")
    if r.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg failed for {dst.name}: {r.stderr[-800:]}")
    tmp.rename(dst)


def save_image(data: bytes, dst: Path, fmt: str) -> None:
    """Resize to <= MAX_IMAGE_SIDE on the long side; keep the original bytes when no resize is needed."""
    from PIL import Image
    im = Image.open(io.BytesIO(data))
    im.load()
    if max(im.size) <= MAX_IMAGE_SIDE and (im.format or "").upper() == fmt and im.mode in ("RGB", "L"):
        dst.write_bytes(data)
        return
    if im.mode not in ("RGB", "L"):
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, "white")
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
    if max(im.size) > MAX_IMAGE_SIDE:
        s = MAX_IMAGE_SIDE / max(im.size)
        im = im.resize((max(1, round(im.size[0] * s)), max(1, round(im.size[1] * s))), Image.LANCZOS)
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    if fmt == "PNG":
        im.save(tmp, "PNG", optimize=True)
    else:
        im.save(tmp, "JPEG", quality=90, optimize=True, progressive=True)
    tmp.rename(dst)


# ---- captions ----
_TS = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def parse_srt(text: str) -> list[tuple[float, float, str]]:
    out = []
    for block in re.split(r"\n\s*\n", text.replace("\ufeff", "").replace("\r\n", "\n").strip()):
        lines = block.strip().split("\n")
        for i, line in enumerate(lines):
            m = _TS.search(line)
            if m:
                g = [int(x) for x in m.groups()]
                a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                body = "\n".join(l.rstrip() for l in lines[i + 1:] if l.strip())
                if body:
                    out.append((a, b, body))
                break
    return out


def _fmt_ts(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def clip_srt(entries, start: float, duration: Optional[float]) -> str:
    end = start + duration if duration is not None else float("inf")
    blocks, n = [], 0
    for a, b, body in entries:
        if b <= start or a >= end:
            continue
        n += 1
        a2, b2 = max(a, start) - start, min(b, end) - start
        blocks.append(f"{n}\n{_fmt_ts(a2)} --> {_fmt_ts(b2)}\n{body}\n")
    return "\n".join(blocks)


# =============================================================================================
# Per-item processing
# =============================================================================================
def video_format(w: int, h: int) -> str:
    return "story_vertical" if h > 1.2 * w else "instream_landscape"


def image_format(w: int, h: int, print_kind: str) -> str:
    if abs(w / h - 1.0) <= 0.05:
        return "feed_square"
    if h > w:
        return f"{print_kind}_portrait"
    return "banner_landscape"


_MIXKIT_FREE = 'data-license="videoFree">Mixkit Stock Video Free License'


def mixkit_video_meta(f: Fetcher, item: Item) -> dict:
    """The clip's own Mixkit page: its licence field must be the Stock Video Free License (Restricted is refused)."""
    page = f"https://mixkit.co/free-stock-video/{item.extra['slug']}-{item.ref}/"
    s = f.get(page).text
    if _MIXKIT_FREE not in s:
        raise LicenseError(f"{item.key}: Mixkit page does not show the Stock Video Free License")
    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", s, re.S)
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style).*?</\1>", "", s, flags=re.S))))
    desc = re.search(r"File Size [\d.]+ MB (.*?) Item", text)
    # the 720p file named on the page itself (older items: /videos/<id>/<id>-720.mp4; newer: /active_storage/...)
    urls = re.findall(r"https://assets\.mixkit\.co/[A-Za-z0-9/_.-]*?" + item.ref + r"[A-Za-z0-9_-]*-720\.mp4", s)
    if not urls:
        raise RuntimeError(f"{item.key}: no 720p file on the Mixkit page")
    return {"source_url": page, "download_url": urls[0],
            "license": "Mixkit Free License", "license_url": LICENSE_URLS["Mixkit Free License"],
            "license_field": "Mixkit Stock Video Free License (item page)",
            "mixkit_title": _strip_html(h1.group(1)) if h1 else None,
            "description": (desc.group(1).strip() if desc else "")[:400]}


def mixkit_music_meta(f: Fetcher, track: str, tag: str) -> dict:
    """A Mixkit music track's name, artist and licence, from the JSON-LD of the tag listing it appears in."""
    s = f.get(f"https://mixkit.co/free-stock-music/tag/{tag}/").text
    url = f"https://assets.mixkit.co/music/{track}/{track}.mp3"
    for blk in re.findall(r'<script type="application/ld\+json">(.*?)</script>', s, re.S):
        try:
            graph = json.loads(blk).get("@graph", [])
        except (ValueError, AttributeError):
            continue
        for g in graph:
            for it in (g.get("itemListElement") or []) if isinstance(g, dict) else []:
                if it.get("url") == url:
                    if it.get("copyrightNotice") != "Mixkit Stock Music Free License":
                        raise LicenseError(f"music {track}: licence {it.get('copyrightNotice')!r}")
                    return {"url": url, "name": it.get("name"), "artist": it.get("byArtist"),
                            "license_url": it.get("license") or MIXKIT_MUSIC_LICENSE_URL}
    raise RuntimeError(f"music {track} not found on the Mixkit '{tag}' listing")


def mux_with_music(video: Path, music: Path, dst: Path, start: Optional[float], duration: Optional[float],
                   src_duration: float, music_start: float = 0.0) -> None:
    """Silent stock clip + music bed -> H.264 / AAC MP4 (same encoding as transcode()); the music is cut to the clip
    with a 0.8 s fade-out and sits at -3 dB."""
    clip = duration if duration is not None else src_duration
    vbudget = VIDEO_SIZE_BUDGET * 8 / clip - AUDIO_BITRATE
    maxrate = int(min(3.0e6, max(0.8e6, vbudget)))
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(video), "-ss", f"{music_start:.3f}", "-i", str(music), "-t", f"{clip:.3f}",
            "-map", "0:v:0", "-map", "1:a:0",
            "-vf", "scale='trunc(min(1280,iw)/2)*2':-2:flags=lanczos,setsar=1",
            "-af", f"volume=-3dB,afade=t=out:st={max(0.0, clip - 0.8):.3f}:d=0.8",
            "-c:v", "libx264", "-threads", "1", "-preset", "slow", "-crf", "23", "-maxrate", str(maxrate),
            "-bufsize", str(maxrate), "-pix_fmt", "yuv420p", "-profile:v", "high",
            "-c:a", "aac", "-b:a", str(AUDIO_BITRATE), "-ac", "2", "-ar", "48000",
            "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart",
            "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact", str(dst) + ".tmp.mp4"]
    log.info("mux %s + music -> %s", video.name, dst.name)
    r = subprocess.run(cmd, capture_output=True, text=True)
    tmp = Path(str(dst) + ".tmp.mp4")
    if r.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg failed for {dst.name}: {r.stderr[-800:]}")
    tmp.rename(dst)


def process_mixkit(f: Fetcher, item: Item, force: bool) -> dict:
    dst = CREATIVES / f"{item.key}.mp4"
    meta = f.cached_meta(item.key, lambda: mixkit_video_meta(f, item))
    music = f.cached_meta(f"mixkit_music_{item.extra['music']}",
                          lambda: mixkit_music_meta(f, item.extra["music"], item.extra["music_tag"]))
    raw = f.download(meta["download_url"], f"mixkit_{item.ref}-720.mp4")
    mp3 = f.download(music["url"], f"mixkit_music_{item.extra['music']}.mp3")
    src = probe(raw)
    if (src["duration_s"] or 0) < 8.0:
        raise RuntimeError(f"{item.key}: shorter than 8 s")
    if src["duration_s"] > MAX_VIDEO_S:
        raise RuntimeError(f"{item.key}: {src['duration_s']:.1f} s is over {MAX_VIDEO_S} s")
    if force or not dst.exists():
        mux_with_music(raw, mp3, dst, item.start, item.duration, src["duration_s"])
    info = probe(dst)
    if info["acodec"] != "aac" or info["vcodec"] != "h264" or info["pix_fmt"] != "yuv420p":
        raise RuntimeError(f"{item.key}: unexpected output codecs {info}")
    if audio_rms(dst) < 0.003:
        raise RuntimeError(f"{item.key}: audio track is silent")
    meta = {**meta, "music": music}
    rights = (f"{item.notes} Music bed: \"{music['name']}\" by {music['artist']}, Mixkit Stock Music Free License "
              f"({music['license_url']}), cut to the clip with a fade-out. Changes: music added, transcoded.")
    excerpt = None
    if item.start is not None or item.duration is not None:
        excerpt = {"start_s": round(item.start or 0.0, 3), "duration_s": item.duration}
    return dict(media_type="video", file=dst, width=info["width"], height=info["height"],
                duration_s=round(info["duration_s"], 3), mime_type="video/mp4",
                format=item.extra.get("format") or video_format(info["width"], info["height"]), meta=meta,
                credit=f"Mixkit (stock video); music \"{music['name']}\" by {music['artist']} (Mixkit)",
                rights_notes=rights, captions_file=None, excerpt=excerpt, description=meta.get("description"))


def wp_image_meta(f: Fetcher, item: Item) -> dict:
    """A WordPress Photo Directory image via the Openverse catalogue: the record must say CC0 and source wordpress."""
    r = f.json(f"https://api.openverse.org/v1/images/{item.ref}/")
    if r.get("license") != "cc0" or r.get("source") != "wordpress":
        raise LicenseError(f"{item.key}: Openverse says license {r.get('license')!r}, source {r.get('source')!r}")
    return {"source_url": r.get("foreign_landing_url") or item.extra["landing"], "download_url": r["url"],
            "license": "CC0 1.0", "license_url": LICENSE_URLS["CC0 1.0"],
            "license_field": f"cc0 {r.get('license_version') or '1.0'} (Openverse record {item.ref}, source wordpress)",
            "description": (r.get("title") or "")[:300]}


def process_video(f: Fetcher, item: Item, force: bool) -> dict:
    if item.kind == "mixkit_video":
        return process_mixkit(f, item, force)
    dst = CREATIVES / f"{item.key}.mp4"
    start, duration, remote_src, src_fps = item.start, item.duration, None, None
    if item.kind == "prelinger":
        meta = f.cached_meta(f"prelinger_{item.ref}", lambda: prelinger_meta(f, item.ref))
        try:
            raw = f.download(meta["download_url"], f"prelinger_{item.ref}.mp4")
        except RuntimeError:
            raw = f.download(meta["fallback_url"], f"prelinger_{item.ref}.mp4")
            meta["download_url"] = meta["fallback_url"]
        credit = "Prelinger Archives, via the Internet Archive"
        notes = (f"Public domain per the Internet Archive item's own license field ({meta['license_url']}). "
                 "Historical commercial shown as an educational example; trademarks and brand names belong to "
                 "their owners; no endorsement implied. Performers appear; no endorsement implied. Courtesy "
                 "credit: Films courtesy of the Prelinger Archives, hosted by the Internet Archive.")
    elif item.kind == "commons_video":
        meta = f.cached_meta(item.key, lambda: commons_meta(f, item.ref))
        raw = f.download(meta["download_url"], item.key + Path(meta["download_url"]).suffix)
        credit = item.attribution or item.credit or _strip_html(meta.get("artist")) or "Wikimedia Commons"
        notes = ""
    elif item.kind == "nasa":
        meta = f.cached_meta(item.key, lambda: nasa_meta(f, item.ref))
        raw = f.download(meta["download_url"], item.key + "_orig.mp4")
        credit = "NASA"
        notes = ""
    elif item.kind == "blender_remote":
        meta = f.cached_meta(item.key, lambda: {
            "source_url": item.extra["page"], "download_url": item.ref, "captions_url": item.extra["srt"],
            "license": "CC BY 3.0", "license_url": LICENSE_URLS["CC BY 3.0"],
            "license_field": "CC BY 3.0 as published on mango.blender.org (no machine-readable field)"})
        raw, remote_src = None, item.ref
        credit = item.attribution
        notes = ""
    else:
        raise ValueError(item.kind)

    if raw is not None:
        src_info = probe(raw)
        src_fps = src_info["fps"]
        if src_info["acodec"] is None:
            raise RuntimeError(f"{item.key}: source has no audio stream")
        if start is None and duration is None and (src_info["duration_s"] or 0) > MAX_VIDEO_S:
            excess = src_info["duration_s"] - TRIM_TARGET_S
            if excess > 3.0:
                raise RuntimeError(f"{item.key}: {src_info['duration_s']:.1f} s is too long to trim")
            start, duration = round(excess / 2, 3), TRIM_TARGET_S
        if (src_info["duration_s"] or 0) < 8.0:
            raise RuntimeError(f"{item.key}: shorter than 8 s")

    if force or not dst.exists():
        if remote_src is not None:
            try:
                transcode(remote_src, dst, start, duration, None, remote=True)
            except RuntimeError as e:  # range seeking failed: download the full file outside the repo
                log.warning("remote seek failed (%s); downloading the full file", e)
                full = f.download(remote_src, Path(remote_src).name)
                transcode(str(full), dst, start, duration, None)
        else:
            transcode(str(raw), dst, start, duration, src_fps, src_duration=src_info["duration_s"])

    info = probe(dst)
    if info["acodec"] != "aac" or info["vcodec"] != "h264" or info["pix_fmt"] != "yuv420p":
        raise RuntimeError(f"{item.key}: unexpected output codecs {info}")
    if info["duration_s"] > MAX_VIDEO_S + 1e-6:
        raise RuntimeError(f"{item.key}: output {info['duration_s']:.2f} s exceeds {MAX_VIDEO_S} s")
    if audio_rms(dst) < 0.003:
        raise RuntimeError(f"{item.key}: audio track is silent")

    # captions
    captions_file = None
    cap_url = meta.get("captions_url")
    if cap_url:
        srt_raw = f.download(cap_url, f"{item.key}_" + Path(cap_url).name if item.kind == "nasa" else Path(cap_url).name)
        text = clip_srt(parse_srt(srt_raw.read_text(encoding="utf-8-sig", errors="replace")), start or 0.0, duration)
        if text.strip():
            cap = CAPTIONS / f"{item.key}.en.srt"
            if force or not cap.exists():
                cap.write_text(text, encoding="utf-8")
            captions_file = f"captions/{cap.name}"

    excerpt = None
    if start is not None or duration is not None:
        excerpt = {"start_s": round(start or 0.0, 3), "duration_s": round(duration, 3) if duration else None}
    rights = " ".join(x for x in (notes, item.notes) if x)
    if excerpt and item.kind == "prelinger":
        rights += f" Trimmed {excerpt['start_s']:.2f} s at the start (and the same at the end) to fit 60 s."
    return dict(
        media_type="video", file=dst, width=info["width"], height=info["height"],
        duration_s=round(info["duration_s"], 3), mime_type="video/mp4",
        format=video_format(info["width"], info["height"]), meta=meta, credit=credit, rights_notes=rights,
        captions_file=captions_file, excerpt=excerpt,
    )


def process_image(f: Fetcher, item: Item, force: bool) -> dict:
    from PIL import Image
    extra: dict = {}
    if item.kind == "contra":
        meta = dict(f.cached_meta("contra_dataset", lambda: contra_meta(f)))
        rows = contra_rows(f)
        row = rows[item.ref]
        data = row["ad_creative"]["bytes"]
        src_fmt = (Image.open(io.BytesIO(data)).format or "PNG").upper()
        fmt = "PNG" if src_fmt == "PNG" else "JPEG"
        credit = CONTRA_CREDIT
        collision = CONTRA_NAME_COLLISIONS.get(item.ref)
        rights = ("CC BY 4.0 (\"Free to use with attribution to Contra Labs\"). Fictional brand, logo and product "
                  "created for the dataset (per Contra Labs).")
        if collision:
            rights += f" Note: the fictional name coincides with an unrelated real mark: {collision}."
        meta["source_url"] = f"https://huggingface.co/datasets/{CONTRA_REPO}"
        extra = {"archetype": row.get("archetype"), "modifiers": row.get("modifiers"),
                 "product": row.get("product"), "palette": row.get("color_palette"),
                 "typography": row.get("typography")}
        description = row.get("product") or ""
    else:
        if item.kind == "commons_image":
            meta = f.cached_meta(item.key, lambda: commons_meta(f, item.ref))
            credit = item.credit or _strip_html(meta.get("artist")) or "Wikimedia Commons"
        elif item.kind == "loc":
            meta = f.cached_meta(item.key, lambda: loc_meta(f, item.ref))
            credit = f"Library of Congress, Prints & Photographs Division, WPA Poster Collection ({meta.get('creator') or 'WPA'})"
        elif item.kind == "aic":
            meta = f.cached_meta(item.key, lambda: aic_meta(f, item.ref))
            credit = f"{meta.get('creator')}. The Art Institute of Chicago (CC0)"
        elif item.kind == "wp_image":
            meta = f.cached_meta(item.key, lambda: wp_image_meta(f, item))
            credit = item.credit
        else:
            raise ValueError(item.kind)
        raw = f.download(meta["download_url"], item.key + ".jpg")
        data = raw.read_bytes()
        fmt = "JPEG"
        rights = item.notes
        description = meta.get("description") or meta.get("loc_title") or meta.get("aic_title") or ""
    dst = CREATIVES / f"{item.key}.{'png' if fmt == 'PNG' else 'jpg'}"
    if force or not dst.exists():
        save_image(data, dst, fmt)
    with Image.open(dst) as im:
        w, h = im.size
    with Image.open(io.BytesIO(data)) as im:
        sw, sh = im.size
    if (sw, sh) != (w, h):
        rights += f" Resized from {sw}x{sh} to {w}x{h} px."
    return dict(media_type="image", file=dst, width=w, height=h, duration_s=None,
                mime_type="image/png" if fmt == "PNG" else "image/jpeg",
                format=item.extra.get("format") or image_format(w, h, item.print_kind), meta=meta, credit=credit,
                rights_notes=rights,
                captions_file=None, excerpt=None, extra=extra, description=description)


# =============================================================================================
# Outputs
# =============================================================================================
def build_record(cid: str, item: Item, res: dict) -> dict:
    meta = res["meta"]
    campaign_id, campaign_name = CAMPAIGNS[item.campaign]
    lic = meta["license"]
    rec = {
        "creative_id": cid,
        "brand": item.brand,
        "product_category": item.product_category,
        "campaign_id": campaign_id,
        "campaign_name": campaign_name,
        "media_type": res["media_type"],
        "format": res["format"],
        "width": res["width"],
        "height": res["height"],
        "duration_s": res["duration_s"],
        "file_name": res["file"].name,
        "mime_type": res["mime_type"],
        "size_bytes": res["file"].stat().st_size,
        "title": item.title,
        "description": (res.get("description") or meta.get("description") or "")[:300] or None,
        "collection": COLLECTION[item.kind],
        "source_url": meta["source_url"],
        "download_url": meta["download_url"],
        "license": lic,
        "license_url": meta.get("license_url") or LICENSE_URLS[lic],
        "license_check": meta.get("license_field"),
        "attribution": item.attribution if lic.startswith("CC BY") else None,
        "credit": res["credit"],
        "rights_notes": res["rights_notes"],
        "excerpt_start_s": (res["excerpt"] or {}).get("start_s"),
        "has_captions": bool(res["captions_file"]),
        "captions_file": res["captions_file"],
        "sha256": hashlib.sha256(res["file"].read_bytes()).hexdigest(),
    }
    if lic.startswith("CC BY") and not rec["attribution"]:
        raise LicenseError(f"{item.key}: {lic} needs an attribution line")
    return rec


COLLECTION = {
    "prelinger": "Prelinger Archives (Internet Archive)",
    "commons_video": "Wikimedia Commons",
    "nasa": "NASA Image and Video Library",
    "blender_remote": "Blender Foundation",
    "contra": "Contra Labs Ad Creative Design Dataset",
    "loc": "Library of Congress",
    "commons_image": "Wikimedia Commons",
    "aic": "Art Institute of Chicago",
    "mixkit_video": "Mixkit (free stock video + music)",
    "wp_image": "WordPress Photo Directory (CC0)",
}


def _collection_label(item: Item) -> str:
    if item.key.startswith("cdc_"):
        return "CDC (via Wikimedia Commons)"
    if item.key.startswith("afn_"):
        return "U.S. Navy / DVIDS (via Wikimedia Commons)"
    if item.key.startswith("blender_"):
        return "Blender Foundation"
    if item.key.startswith("unsplash_"):
        return "Unsplash CC0 (via Wikimedia Commons)"
    return COLLECTION[item.kind]


def dataset_label_rows(records: list[dict], items: dict[str, Item], contra_extra: dict[str, dict]) -> list[dict]:
    feat = tx.FEATURES_BY_NAME["core_message_appeal"]
    rows = []
    for rec in records:
        key = rec["_key"]
        if items[key].kind != "contra":
            continue
        ex = contra_extra[key]
        arch, mod = ex.get("archetype"), ex.get("modifiers")
        value = CONTRA_APPEAL.get(arch)
        if value is None or (mod and mod in CONTRA_SKIP_MODIFIERS.get(arch, set())):
            continue
        assert value in feat.values
        row = dict.fromkeys(tx.FINGERPRINT_COLUMNS)
        row.update(
            creative_id=rec["creative_id"], media_type="image", feature_name=feat.name,
            feature_category=feat.category, applicability=tx.APPLICABLE, raw_value=value, numeric_value=None,
            normalized_score=None, unit=None, is_approximate=False, confidence=1.0,
            evidence=f"Contra Labs brief archetype: {arch}" + (f" (modifier: {mod})" if mod else ""),
            source="dataset", model=CONTRA_REPO, prompt_version=None, extracted_at=CONTRA_REV_DATE,
        )
        rows.append(row)
    return rows


def _md(s: Optional[str]) -> str:
    return (s or "").replace("|", "\\|").replace("\n", " ")


def blender_line(with_tears_of_steel: bool) -> str:
    """The Blender Foundation credit; the Tears of Steel part only when those excerpts are in the library."""
    tos = ("\"(CC) Blender Foundation | mango.blender.org\" (Tears of Steel, CC BY 3.0); " if with_tears_of_steel else "")
    rights = (" Tears of Steel actors keep their personality rights (\"OK for technical demos\" but \"not to use the "
              "actor for making a commercial\")." if with_tears_of_steel else "")
    return ("* **Blender Foundation** open movies (CC BY): \"© copyright Blender Foundation | www.sintel.org\" "
            f"(Sintel, CC BY 3.0); {tos}\"(CC) Blender Foundation | studio.blender.org\" (Coffee Run, CC BY 4.0). "
            f"Changes: excerpted and transcoded.{rights}")


def write_attribution(records: list[dict], items: dict[str, Item]) -> None:
    by_lic: dict[str, int] = {}
    for r in records:
        by_lic[r["license"]] = by_lic.get(r["license"], 0) + 1
    lines = [
        "# Asset attribution",
        "",
        "Every creative this project uses (fetched from its original source into `assets/creatives/` locally, or into "
        "the creatives volume by the setup job) is real and free to use: openly licensed (public domain, CC0 or CC BY) "
        "or, for the modern vertical social batch, free-licence stock (Mixkit Free License: free commercial use, no "
        "attribution required, no resale or redistribution as stock). "
        "This file is generated by `scripts/fetch_assets.py` from `assets/manifest.json`; the manifest holds the "
        "same information per asset (`license`, `attribution`, `credit`, `rights_notes`, `source_url`).",
        "",
        "Counts by license: " + ", ".join(f"{k}: {v}" for k, v in sorted(by_lic.items())) + f" (total {len(records)}).",
        "",
        "## General notice",
        "",
        "* **Trademarks** and brand names shown in historical commercials, posters and print ads belong to their "
        "respective owners. They are shown as historical and educational examples of advertising; **no "
        "endorsement** by, or affiliation with, any brand owner is implied. Campaign performance, audiences "
        "and spend in this demo are **synthetic**.",
        "* **People** appearing in the creatives (actors, performers, service members, astronauts, models) do not "
        "endorse this demo or Databricks. Stock photos carry no model release.",
        "* **U.S. government works** (CDC, U.S. Navy / DVIDS, NASA, USDA via the National Archives, WPA via the "
        "Library of Congress) are in the public domain in the U.S. Their use does not imply endorsement by the "
        "agency; agency names, seals and logos must not be used to suggest endorsement.",
        f"  * DVIDS: \"{DVIDS_DISCLAIMER}\"",
        "  * NASA: NASA does not endorse products or services; the NASA insignia and logos are protected "
        "(NASA Images and Media Usage Guidelines). Credit: NASA.",
        "  * CDC: content is unaltered apart from transcoding; no CDC/HHS endorsement implied.",
        "* **Prelinger Archives**: films courtesy of the Prelinger Archives, hosted by the Internet Archive "
        "(public domain per each item's license field). Long spots are trimmed by under a second at each end "
        "to fit 60 s; otherwise unaltered apart from transcoding.",
        blender_line(any("Tears of Steel" in (r.get("title") or "") for r in records)),
        "* **Contra Labs** Ad Creative Design Dataset (Preview), CC BY 4.0, \"Free to use with attribution to "
        f"Contra Labs\" (https://huggingface.co/datasets/{CONTRA_REPO}, revision `{CONTRA_REV[:12]}`). All brands, "
        "logos and products are fictional (per Contra Labs); some fictional names coincide with unrelated "
        "real marks (noted per asset in the manifest). Changes: resized to at most 1568 px.",
        "* **Art Institute of Chicago** public-domain images are released under CC0; **Library of Congress** WPA "
        "posters: \"No known restrictions on publication\".",
        "* **Mixkit** (Envato) stock video, Stock Video Free License (each item page's licence field checked; "
        "\"Restricted\" items are not used), with a music bed under the Mixkit Stock Music Free License "
        f"({MIXKIT_MUSIC_LICENSE_URL}). Changes: music added and cut to the clip with a fade-out, transcoded. The clips "
        "are unbranded stock: no logo, brand or text was added; people shown are stock models and do not endorse "
        "this demo. Not Creative Commons: free for commercial use without attribution, but the files may not be "
        "resold or redistributed as stock.",
        "* **WordPress Photo Directory** photos are CC0 (licence read from the Openverse catalogue record).",
        "",
        "### Dataset reference labels",
        "",
        "`assets/dataset_labels.json` holds `source = \"dataset\"` reference labels derived from the Contra Labs "
        "brief archetypes, only where the mapping to the taxonomy is unambiguous: Promotional / Offer (no "
        "modifier or Seasonal) \u2192 `core_message_appeal = value_price`; Lifestyle / In-Use \u2192 "
        "`aspirational_lifestyle`; Feature Callout \u2192 `functional_benefit`; Social Proof \u2192 "
        "`social_proof`. Skipped: Hero Launch (no single appeal) and Promotional / Offer + Urgency (value_price vs "
        "urgency_scarcity is ambiguous). The raw archetype is kept in `evidence`.",
        "",
        "## Assets",
        "",
        "| ID | Title | Brand | Collection | License | Credit line | Source |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in records:
        credit = r["attribution"] or r["credit"]
        lines.append(
            f"| {r['creative_id']} | {_md(r['title'])} (`{r['file_name']}`) | {_md(r['brand'])} | "
            f"{_md(r['collection'])} | [{r['license']}]({r['license_url']}) | {_md(credit)} | "
            f"[source]({r['source_url']}) |")
    lines += ["", "## Rights notes per asset", ""]
    for r in records:
        lines.append(f"* **{r['creative_id']}** {_md(r['title'])}: {_md(r['rights_notes'])}")
    ATTRIBUTION.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _ascii(s: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def render_contact_sheet(records: list[dict]) -> None:
    """Image thumbnails + 3 frames per video, labelled with creative id."""
    import av
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.load_default(size=13)
    except TypeError:
        font = ImageFont.load_default()
    FW, FH, LABEL = 200, 150, 18
    vids = [r for r in records if r["media_type"] == "video"]
    imgs = [r for r in records if r["media_type"] == "image"]
    vcols, icols, IT = 3, 9, 200
    vtile_w, vtile_h = 3 * FW + 12, FH + LABEL + 8
    width = max(vcols * vtile_w, icols * (IT + 8)) + 8
    vrows = -(-len(vids) // vcols)
    irows = -(-len(imgs) // icols)
    height = 30 + vrows * vtile_h + 30 + irows * (IT + LABEL + 8) + 8
    sheet = Image.new("RGB", (width, height), (245, 245, 245))
    dr = ImageDraw.Draw(sheet)
    dr.text((8, 8), f"Videos ({len(vids)}): frames at 10% / 50% / 90%", fill="black", font=font)
    y0 = 30
    for i, r in enumerate(vids):
        x, y = 8 + (i % vcols) * vtile_w, y0 + (i // vcols) * vtile_h
        dr.text((x, y), f"{r['creative_id']} {_ascii(r['brand'])[:22]} {r['duration_s']:.0f}s", fill="black", font=font)
        path = CREATIVES / r["file_name"]
        with av.open(str(path)) as c:
            v = c.streams.video[0]
            for j, frac in enumerate((0.1, 0.5, 0.9)):
                t = r["duration_s"] * frac
                c.seek(int(t * 1e6), backward=True)
                im = None
                for fm in c.decode(v):
                    im = fm.to_image()
                    if fm.time is not None and fm.time >= t - 0.05:
                        break
                if im is not None:
                    im.thumbnail((FW, FH))
                    sheet.paste(im, (x + j * (FW + 2), y + LABEL))
    y0 = 30 + vrows * vtile_h + 4
    dr.text((8, y0), f"Images ({len(imgs)})", fill="black", font=font)
    y0 += 26
    for i, r in enumerate(imgs):
        x, y = 8 + (i % icols) * (IT + 8), y0 + (i // icols) * (IT + LABEL + 8)
        dr.text((x, y), f"{r['creative_id']} {_ascii(r['brand'])[:18]}", fill="black", font=font)
        with Image.open(CREATIVES / r["file_name"]) as im:
            im = im.convert("RGB")
            im.thumbnail((IT, IT))
            sheet.paste(im, (x, y + LABEL))
    # 256-colour palette (dithered) keeps the sheet small; it is only for a visual check
    sheet.quantize(256, method=Image.Quantize.MEDIANCUT).save(CONTACT_SHEET, optimize=True)


# =============================================================================================
# Main
# =============================================================================================
def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cache", type=Path, default=DEFAULT_CACHE, help="download / metadata cache (outside the repo)")
    ap.add_argument("--refresh-meta", action="store_true", help="re-verify licenses and metadata online")
    ap.add_argument("--force", action="store_true", help="rebuild output files even if they exist")
    ap.add_argument("--no-contact-sheet", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if ROOT in args.cache.resolve().parents:
        ap.error("the cache must live outside the repository")

    CREATIVES.mkdir(parents=True, exist_ok=True)
    CAPTIONS.mkdir(parents=True, exist_ok=True)
    f = Fetcher(args.cache, refresh_meta=args.refresh_meta)
    items = {it.key: it for it in CATALOG}
    assert len(items) == len(CATALOG), "duplicate catalog keys"

    records, failures, contra_extra = [], [], {}
    for n, item in enumerate(CATALOG, start=1):
        cid = f"CR-{n:04d}"
        if cid in EXCLUDED:
            log.info("skip %s %s: excluded in this copy", cid, item.key)
            items.pop(item.key, None)  # its files count as stale below
            continue
        try:
            is_video = item.kind in VIDEO_KINDS
            res = process_video(f, item, args.force) if is_video else process_image(f, item, args.force)
            rec = build_record(cid, item, res)
            rec["collection"] = _collection_label(item)
            rec["_key"] = item.key
            records.append(rec)
            if item.kind == "contra":
                contra_extra[item.key] = res["extra"]
        except Exception as e:  # skip, never substitute
            log.error("SKIP %s %s: %s", cid, item.key, e)
            failures.append((cid, item.key, str(e)))

    labels = dataset_label_rows(records, items, contra_extra)
    # Remove outputs of items no longer in the catalog (outputs of items that failed this run are kept).
    for d, suffixes in ((CREATIVES, (".mp4", ".jpg", ".png")), (CAPTIONS, (".en.srt",))):
        for p in d.iterdir():
            if p.is_file() and not any(p.name == k + s for k in items for s in suffixes):
                log.info("remove stale %s", p.relative_to(ASSETS))
                p.unlink()
    caps = {r["captions_file"] for r in records if r["captions_file"]}
    for r in records:
        r.pop("_key")
    MANIFEST.write_text(json.dumps(records, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    DATASET_LABELS.write_text(json.dumps(labels, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    write_attribution(records, items)
    if not args.no_contact_sheet:
        render_contact_sheet(records)

    total = sum(r["size_bytes"] for r in records)
    by = {}
    for r in records:
        by.setdefault((r["media_type"], r["license"]), 0)
        by[(r["media_type"], r["license"])] += 1
    print(f"\n{len(records)} creatives ({sum(r['media_type'] == 'video' for r in records)} videos, "
          f"{sum(r['media_type'] == 'image' for r in records)} images), {total / 1e6:.1f} MB; "
          f"{len(labels)} dataset reference rows; {len(caps)} caption files")
    for k, v in sorted(by.items()):
        print(f"  {k[0]:5s} {k[1]:13s} {v}")
    if failures:
        print(f"{len(failures)} skipped:")
        for cid, key, err in failures:
            print(f"  {cid} {key}: {err[:200]}")
    return 0



# =============================================================================================
# Deploy-time fetch into a Unity Catalog volume (notebook 00 / the setup job, when the bundle carries no media)
# =============================================================================================
EGRESS_PROBES = ("https://archive.org", "https://huggingface.co", "https://commons.wikimedia.org",
                 "https://images-api.nasa.gov", "https://mixkit.co")


class EgressBlocked(RuntimeError):
    """The workspace cannot reach the creatives' original sources (serverless network policy)."""


def check_egress(timeout_s: float = 15.0) -> dict:
    """HEAD each source host once. Returns {host: status or error}; raises EgressBlocked when none is reachable."""
    out, ok = {}, 0
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=timeout_s, follow_redirects=True) as c:
        for url in EGRESS_PROBES:
            try:
                r = c.head(url)
                out[url] = r.status_code
                ok += 1
            except Exception as e:  # noqa: BLE001 - report every host
                out[url] = f"{type(e).__name__}: {e}"[:160]
    if not ok:
        raise EgressBlocked(
            "No creative source is reachable from this workspace (" + "; ".join(f"{k}: {v}" for k, v in out.items())
            + "). The 'download sample creatives' job downloads the openly licensed sample creatives from their "
              "original sources (nothing is committed), so it needs internet egress to these hosts. Allow them in the "
              "workspace's serverless network policy and re-run that job, or copy your own creatives into the volume.")
    return out


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


FETCH_STATE = "_fetch_state.json"  # in the volume: what fetch_into wrote (file -> sha256, source_url)


def fetch_into(volume_dir: str, cache_dir: str, staging_dir: str, expected: list[dict]) -> dict:
    """Make ``volume_dir`` hold every creative of ``expected`` (the committed manifest), idempotently.

    A creative whose file is already in the volume with the manifest's sha256 (and its captions file, if it has one)
    is skipped: no download, no encode. Everything else is fetched from its original source, encoded in a local
    staging folder (ffmpeg needs seekable output) and copied into the volume. Contra Labs items are always
    re-read (small, and their dataset annotations become the ``dataset`` reference labels).

    Returns {"records": manifest rows for the volume, "dataset_labels": rows, "fetched": [...], "skipped": [...],
    "failed": [(creative_id, key, error)], "sha_mismatch": [...]}.
    """
    import shutil

    global CREATIVES, CAPTIONS
    vol, staging = Path(volume_dir), Path(staging_dir)
    CREATIVES, CAPTIONS = staging / "creatives", staging / "captions"
    CREATIVES.mkdir(parents=True, exist_ok=True)
    CAPTIONS.mkdir(parents=True, exist_ok=True)
    (vol / "captions").mkdir(parents=True, exist_ok=True)
    by_id = {r["creative_id"]: r for r in expected}
    f = Fetcher(Path(cache_dir))
    items = {it.key: it for it in CATALOG}
    records, failed, fetched, skipped, mismatch, contra_extra = [], [], [], [], [], {}
    # The volume's own record of what this function wrote last time (file name -> sha256 and source). Encoders and
    # sources drift, so a re-encoded file is often not byte-identical to the committed manifest; without this state
    # every such creative would be downloaded and encoded again on each setup run.
    state_path = vol / FETCH_STATE
    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    except (OSError, ValueError):
        state = {}
    new_state = {}
    for n, item in enumerate(CATALOG, start=1):
        cid = f"CR-{n:04d}"
        exp = by_id.get(cid)
        if exp is None or cid in EXCLUDED:
            continue  # not in the committed manifest (e.g. failed when the manifest was built): never substituted
        target = vol / exp["file_name"]
        cap_ok = not exp.get("captions_file") or (vol / exp["captions_file"]).exists()
        if item.kind != "contra" and target.exists() and cap_ok:
            have = _sha256(target)
            prev = state.get(exp["file_name"]) or {}
            # No state file at all = a volume filled before the state existed, by this same function: trust its
            # non-empty files once and record them, rather than re-encoding everything that drifted.
            legacy = not state and target.stat().st_size > 0
            if (have == exp.get("sha256") or legacy
                    or (have == prev.get("sha256") and prev.get("source_url") == exp.get("source_url"))):
                records.append({**exp, "sha256": have, "_key": item.key})
                skipped.append(cid)
                new_state[exp["file_name"]] = {"sha256": have, "source_url": exp.get("source_url")}
                if have != exp.get("sha256"):
                    mismatch.append(cid)  # present from an earlier run, just not byte-identical to the manifest
                continue
        try:
            is_video = item.kind in VIDEO_KINDS
            res = process_video(f, item, False) if is_video else process_image(f, item, False)
            rec = build_record(cid, item, res)
            rec["collection"] = _collection_label(item)
            rec["_key"] = item.key
            if not (target.exists() and _sha256(target) == rec["sha256"]):
                shutil.copyfile(res["file"], target)
                fetched.append(cid)
            else:
                skipped.append(cid)
            if res.get("captions_file"):
                shutil.copyfile(staging / res["captions_file"], vol / res["captions_file"])
            new_state[exp["file_name"]] = {"sha256": rec["sha256"], "source_url": exp.get("source_url")}
            if rec["sha256"] != exp.get("sha256"):
                mismatch.append(cid)  # encoder / source drift: the file is real, just not byte-identical
            records.append(rec)
            if item.kind == "contra":
                contra_extra[item.key] = res["extra"]
        except Exception as e:  # skip, never substitute
            log.error("SKIP %s %s: %s", cid, item.key, e)
            failed.append((cid, item.key, str(e)[:300]))
    try:
        state_path.write_text(json.dumps(new_state, indent=1, sort_keys=True), encoding="utf-8")
    except OSError as e:  # the state only saves time; never fail the fetch over it
        log.warning("could not write %s: %s", state_path, e)
    labels = dataset_label_rows([r for r in records if items[r["_key"]].kind != "contra" or r["_key"] in contra_extra],
                                items, contra_extra)
    for r in records:
        r.pop("_key", None)
    return {"records": records, "dataset_labels": labels, "fetched": fetched, "skipped": skipped,
            "failed": failed, "sha_mismatch": mismatch}


def download_samples(volume_dir: str, expected: list[dict], work_dir: Optional[str] = None) -> dict:
    """The optional "download sample creatives" job: best-effort :func:`fetch_into`. Never raises for unreachable
    sources or failed items (the samples are optional; setup works on whatever is in the volume). Writes the open
    datasets' labels to ``_meta/dataset_labels.json`` in the volume. Returns a summary: status, fetched, present,
    failed, total, and ``detail`` / ``failures`` when something went wrong."""
    import tempfile

    total = len(expected)
    try:
        egress = check_egress()
    except EgressBlocked as e:
        return {"status": "skipped: no internet egress", "detail": str(e), "fetched": 0, "present": 0,
                "failed": total, "total": total, "failures": []}
    work = work_dir or tempfile.mkdtemp(prefix="ci-assets-")
    try:
        res = fetch_into(volume_dir, cache_dir=os.path.join(work, "cache"), staging_dir=os.path.join(work, "out"),
                         expected=expected)
    except Exception as e:  # noqa: BLE001 - optional: report, never fail the job
        return {"status": f"stopped: {type(e).__name__}", "detail": str(e)[:500], "fetched": 0, "present": 0,
                "failed": total, "total": total, "failures": [], "egress": egress}
    meta = Path(volume_dir) / "_meta"
    meta.mkdir(parents=True, exist_ok=True)
    (meta / "dataset_labels.json").write_text(json.dumps(res["dataset_labels"], indent=1, ensure_ascii=False),
                                              encoding="utf-8")
    return {"status": "done", "fetched": len(res["fetched"]), "present": len(res["skipped"]),
            "failed": len(res["failed"]), "total": total, "failures": res["failed"], "egress": egress}


if __name__ == "__main__":
    sys.exit(main())
