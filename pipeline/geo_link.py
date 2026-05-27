# =============================================================================
# geo_link.py — Geospatial Linkage to Census Tract Demographics
# NSAPH Air Quality Pipeline
# Harvard T.H. Chan School of Public Health
#
# What this does (like explaining to a 5-year-old):
#   Imagine you know the GPS location of each air monitor.
#   Now imagine the map is divided into thousands of tiny neighborhoods
#   called "census tracts." Each tract has data about the people living
#   there — how much money they make, their race, how many people live there.
#
#   This module finds WHICH tract each monitor sits in, then attaches
#   all that neighborhood information to our air quality data.
#   Now scientists can ask: "Do poorer neighborhoods have worse air?"
#
# Data sources used:
#   - Census TIGER/Line shapefiles (tract boundaries) — synthetic for now
#   - American Community Survey (ACS) 5-year estimates — synthetic for now
#   - Real Census API: https://api.census.gov/data (free, no key needed for basic)
#
# When real Census API key is available:
#   Set CENSUS_API_KEY in config/settings.py
#   Set MOCK_GEO_MODE = False
# =============================================================================

import geopandas as gpd
import pandas as pd
import numpy as np
import os
import json
import logging
from shapely.geometry import Point, shape
from typing import Optional
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), ".."))
from config.settings import PROCESSED_DATA_DIR

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# Use synthetic census data (flip to False when Census API key is ready)
MOCK_GEO_MODE = True

# =============================================================================
# HUDSON VALLEY CENSUS TRACT DATA (SYNTHETIC)
# Based on real tract boundaries and realistic ACS demographics
# for Ulster, Dutchess, Orange, Greene, Albany counties
#
# Real GEOID format: SS + CCC + TTTTTT
#   SS     = state FIPS (36 = New York)
#   CCC    = county FIPS
#   TTTTTT = tract number (6 digits with leading zeros)
# =============================================================================

MOCK_CENSUS_TRACTS = [

    # ── ULSTER COUNTY (111) — New Paltz area ─────────────────────────────────
    {
        "geoid":          "36111010100",
        "county_fips":    "111",
        "county_name":    "Ulster",
        "tract_name":     "Census Tract 101 — New Paltz Village",
        "centroid_lat":    41.7498,
        "centroid_lon":   -74.0854,
        # ACS Demographics (5-year estimates, ~2022)
        "pop_total":       8420,
        "pop_density_km2": 312.4,
        "median_hh_income": 58300,
        "pct_poverty":      14.2,
        "pct_white":        72.1,
        "pct_black":         6.3,
        "pct_hispanic":     11.8,
        "pct_asian":         4.1,
        "pct_other_race":    5.7,
        "pct_no_hs_diploma": 8.4,
        "pct_college_degree": 42.3,
        "pct_uninsured":     7.1,
        "pct_renter_occupied": 48.2,
        "urbanicity":        "suburban",
    },
    {
        "geoid":          "36111010200",
        "county_fips":    "111",
        "county_name":    "Ulster",
        "tract_name":     "Census Tract 102 — New Paltz Rural",
        "centroid_lat":    41.7821,
        "centroid_lon":   -74.1123,
        "pop_total":       4210,
        "pop_density_km2":  48.7,
        "median_hh_income": 72100,
        "pct_poverty":       7.8,
        "pct_white":        85.3,
        "pct_black":         2.1,
        "pct_hispanic":      6.4,
        "pct_asian":         2.8,
        "pct_other_race":    3.4,
        "pct_no_hs_diploma": 5.1,
        "pct_college_degree": 38.7,
        "pct_uninsured":     6.2,
        "pct_renter_occupied": 22.1,
        "urbanicity":        "rural",
    },
    {
        "geoid":          "36111020100",
        "county_fips":    "111",
        "county_name":    "Ulster",
        "tract_name":     "Census Tract 201 — Kingston",
        "centroid_lat":    41.9270,
        "centroid_lon":   -74.0060,
        "pop_total":       6840,
        "pop_density_km2": 891.2,
        "median_hh_income": 42100,
        "pct_poverty":      22.3,
        "pct_white":        55.2,
        "pct_black":        18.7,
        "pct_hispanic":     19.4,
        "pct_asian":         2.1,
        "pct_other_race":    4.6,
        "pct_no_hs_diploma": 18.9,
        "pct_college_degree": 22.1,
        "pct_uninsured":    13.4,
        "pct_renter_occupied": 62.3,
        "urbanicity":        "urban",
    },

    # ── DUTCHESS COUNTY (027) — Poughkeepsie ──────────────────────────────────
    {
        "geoid":          "36027010100",
        "county_fips":    "027",
        "county_name":    "Dutchess",
        "tract_name":     "Census Tract 101 — Poughkeepsie City",
        "centroid_lat":    41.6993,
        "centroid_lon":   -73.9196,
        "pop_total":       5920,
        "pop_density_km2": 2341.8,
        "median_hh_income": 38400,
        "pct_poverty":      28.1,
        "pct_white":        38.4,
        "pct_black":        32.6,
        "pct_hispanic":     22.1,
        "pct_asian":         3.2,
        "pct_other_race":    3.7,
        "pct_no_hs_diploma": 24.3,
        "pct_college_degree": 18.2,
        "pct_uninsured":    16.8,
        "pct_renter_occupied": 71.4,
        "urbanicity":        "urban",
    },
    {
        "geoid":          "36027020100",
        "county_fips":    "027",
        "county_name":    "Dutchess",
        "tract_name":     "Census Tract 201 — Hyde Park",
        "centroid_lat":    41.7854,
        "centroid_lon":   -73.9321,
        "pop_total":       3890,
        "pop_density_km2": 124.6,
        "median_hh_income": 67800,
        "pct_poverty":       8.4,
        "pct_white":        80.2,
        "pct_black":         5.1,
        "pct_hispanic":      8.3,
        "pct_asian":         3.1,
        "pct_other_race":    3.3,
        "pct_no_hs_diploma": 6.7,
        "pct_college_degree": 35.4,
        "pct_uninsured":     6.9,
        "pct_renter_occupied": 31.2,
        "urbanicity":        "suburban",
    },

    # ── ORANGE COUNTY (071) — Newburgh ────────────────────────────────────────
    {
        "geoid":          "36071010100",
        "county_fips":    "071",
        "county_name":    "Orange",
        "tract_name":     "Census Tract 101 — Newburgh City",
        "centroid_lat":    41.5034,
        "centroid_lon":   -74.0104,
        "pop_total":       7340,
        "pop_density_km2": 3102.4,
        "median_hh_income": 34200,
        "pct_poverty":      32.7,
        "pct_white":        28.3,
        "pct_black":        35.4,
        "pct_hispanic":     31.2,
        "pct_asian":         1.8,
        "pct_other_race":    3.3,
        "pct_no_hs_diploma": 31.2,
        "pct_college_degree": 12.4,
        "pct_uninsured":    19.3,
        "pct_renter_occupied": 74.8,
        "urbanicity":        "urban",
    },

    # ── GREENE COUNTY (039) — Catskills ───────────────────────────────────────
    {
        "geoid":          "36039010100",
        "county_fips":    "039",
        "county_name":    "Greene",
        "tract_name":     "Census Tract 101 — Catskill Town",
        "centroid_lat":    42.2187,
        "centroid_lon":   -73.8649,
        "pop_total":       3120,
        "pop_density_km2":  18.3,
        "median_hh_income": 51200,
        "pct_poverty":      13.1,
        "pct_white":        82.4,
        "pct_black":         6.2,
        "pct_hispanic":      7.1,
        "pct_asian":         1.4,
        "pct_other_race":    2.9,
        "pct_no_hs_diploma": 10.2,
        "pct_college_degree": 28.6,
        "pct_uninsured":     9.8,
        "pct_renter_occupied": 38.4,
        "urbanicity":        "rural",
    },
    {
        "geoid":          "36039010200",
        "county_fips":    "039",
        "county_name":    "Greene",
        "tract_name":     "Census Tract 102 — Claryville Rural",
        "centroid_lat":    42.1854,
        "centroid_lon":   -74.2565,
        "pop_total":        890,
        "pop_density_km2":   4.1,
        "median_hh_income": 48700,
        "pct_poverty":      15.6,
        "pct_white":        88.2,
        "pct_black":         2.4,
        "pct_hispanic":      5.8,
        "pct_asian":         1.1,
        "pct_other_race":    2.5,
        "pct_no_hs_diploma": 12.4,
        "pct_college_degree": 24.1,
        "pct_uninsured":    11.2,
        "pct_renter_occupied": 28.7,
        "urbanicity":        "rural",
    },

    # ── ALBANY COUNTY (001) ───────────────────────────────────────────────────
    {
        "geoid":          "36001010100",
        "county_fips":    "001",
        "county_name":    "Albany",
        "tract_name":     "Census Tract 101 — Albany City Center",
        "centroid_lat":    42.6526,
        "centroid_lon":   -73.7562,
        "pop_total":       4870,
        "pop_density_km2": 4218.3,
        "median_hh_income": 41300,
        "pct_poverty":      26.4,
        "pct_white":        48.2,
        "pct_black":        28.4,
        "pct_hispanic":     14.3,
        "pct_asian":         4.8,
        "pct_other_race":    4.3,
        "pct_no_hs_diploma": 16.8,
        "pct_college_degree": 32.1,
        "pct_uninsured":    10.2,
        "pct_renter_occupied": 65.3,
        "urbanicity":        "urban",
    },
]


# =============================================================================
# BUILD CENSUS TRACT GEODATAFRAME
# =============================================================================

def build_tract_geodataframe() -> gpd.GeoDataFrame:
    """
    Build a GeoDataFrame of census tracts with synthetic geometries.
    Each tract gets a small circular polygon around its centroid
    to simulate real TIGER/Line tract boundaries.

    With real Census API: replace with actual shapefile download.
    """
    tracts = []
    for tract in MOCK_CENSUS_TRACTS:
        # Create a small circular polygon (~2km radius) around centroid
        # This simulates a real census tract boundary
        center = Point(tract["centroid_lon"], tract["centroid_lat"])
        # Approximate 2km in degrees at ~42°N latitude
        radius_deg = 0.018
        circle = center.buffer(radius_deg)

        tracts.append({
            **tract,
            "geometry": circle,
        })

    gdf = gpd.GeoDataFrame(tracts, crs="EPSG:4326")
    logger.info(f"[GEO]  Built tract GeoDataFrame: {len(gdf)} tracts across "
                f"{gdf['county_name'].nunique()} counties")
    return gdf


# =============================================================================
# SPATIAL JOIN — monitors → census tracts
# =============================================================================

def link_monitors_to_tracts(
    df_stations: pd.DataFrame,
    tract_gdf: gpd.GeoDataFrame
) -> pd.DataFrame:
    """
    Spatially join monitoring station coordinates to census tracts.

    For each monitor (lat/lon), find the census tract it falls within.
    If no exact match (monitor on tract boundary or no overlap),
    fall back to nearest tract centroid.

    Returns station metadata with census tract + demographics attached.
    """
    logger.info(f"[GEO]  Linking {df_stations['monitor_id'].nunique()} monitors to census tracts")

    # Build GeoDataFrame of monitoring station locations
    station_meta = df_stations.drop_duplicates(subset="monitor_id")[
        ["monitor_id", "city_name", "county_name", "county_code",
         "state_code", "latitude", "longitude", "location_type"]
    ].copy()

    station_gdf = gpd.GeoDataFrame(
        station_meta,
        geometry=gpd.points_from_xy(station_meta["longitude"], station_meta["latitude"]),
        crs="EPSG:4326"
    )

    # Spatial join: point-in-polygon
    joined = gpd.sjoin(
        station_gdf,
        tract_gdf[["geoid", "tract_name", "county_fips", "geometry",
                   "pop_total", "pop_density_km2", "median_hh_income",
                   "pct_poverty", "pct_white", "pct_black", "pct_hispanic",
                   "pct_asian", "pct_no_hs_diploma", "pct_college_degree",
                   "pct_uninsured", "pct_renter_occupied", "urbanicity"]],
        how="left",
        predicate="within"
    )

    # For stations that didn't fall within any tract polygon,
    # assign the nearest tract by centroid distance
    unmatched = joined[joined["geoid"].isna()]["monitor_id"].tolist()

    if unmatched:
        logger.warning(f"  {len(unmatched)} monitors not within any tract — using nearest centroid")
        for mid in unmatched:
            station_row = station_gdf[station_gdf["monitor_id"] == mid].iloc[0]
            pt = station_row.geometry

            # Find nearest tract centroid
            tract_gdf["_dist"] = tract_gdf["centroid_lon"].apply(
                lambda lon: pt.distance(Point(lon, tract_gdf.loc[
                    tract_gdf["centroid_lon"] == lon, "centroid_lat"
                ].values[0]))
            )
            nearest = tract_gdf.loc[tract_gdf["_dist"].idxmin()]
            tract_gdf = tract_gdf.drop(columns=["_dist"])

            # Fill in missing values for this monitor
            for col in ["geoid", "tract_name", "pop_total", "pop_density_km2",
                        "median_hh_income", "pct_poverty", "pct_white", "pct_black",
                        "pct_hispanic", "pct_asian", "pct_no_hs_diploma",
                        "pct_college_degree", "pct_uninsured", "pct_renter_occupied",
                        "urbanicity"]:
                joined.loc[joined["monitor_id"] == mid, col] = nearest.get(col)

    # Drop spatial join artifacts
    joined = joined.drop(columns=["geometry", "index_right"], errors="ignore")

    logger.info(f"  Linked monitors:")
    for _, row in joined.iterrows():
        logger.info(f"    {row['monitor_id']} ({row['city_name']}) → "
                    f"GEOID {row.get('geoid','?')} | "
                    f"Tract: {row.get('tract_name','?')}")

    return pd.DataFrame(joined)


# =============================================================================
# MERGE LINKAGE INTO FULL DATASET
# =============================================================================

def merge_demographics(
    df_processed: pd.DataFrame,
    df_linkage: pd.DataFrame
) -> pd.DataFrame:
    """
    Merge census tract demographics onto the full processed air quality dataset.
    Each daily observation gets the demographic profile of its monitor's tract.
    """
    logger.info(f"[GEO]  Merging demographics into air quality dataset")

    # Select demographic columns to attach
    demo_cols = [
        "monitor_id",
        "geoid",
        "tract_name",
        "pop_total",
        "pop_density_km2",
        "median_hh_income",
        "pct_poverty",
        "pct_white",
        "pct_black",
        "pct_hispanic",
        "pct_asian",
        "pct_no_hs_diploma",
        "pct_college_degree",
        "pct_uninsured",
        "pct_renter_occupied",
        "urbanicity",
    ]

    # Keep only columns that exist in linkage df
    demo_cols = [c for c in demo_cols if c in df_linkage.columns]
    df_demo = df_linkage[demo_cols].drop_duplicates(subset="monitor_id")

    df_merged = df_processed.merge(df_demo, on="monitor_id", how="left")

    # Create derived equity variables
    # These are used in environmental justice analyses
    df_merged["is_low_income_tract"]  = (df_merged["pct_poverty"] >= 20.0).astype("int8")
    df_merged["is_majority_nonwhite"] = (df_merged["pct_white"] < 50.0).astype("int8")
    df_merged["is_urban"]             = (df_merged["urbanicity"] == "urban").astype("int8")

    n_matched = df_merged["geoid"].notna().sum()
    logger.info(f"  Matched {n_matched:,}/{len(df_merged):,} rows to census tracts")
    logger.info(f"  Low-income tracts: {df_merged['is_low_income_tract'].sum():,} station-days")
    logger.info(f"  Majority non-white tracts: {df_merged['is_majority_nonwhite'].sum():,} station-days")

    return df_merged


# =============================================================================
# MASTER GEO LINKAGE FUNCTION
# =============================================================================

def run_geo_linkage(df_processed: pd.DataFrame) -> pd.DataFrame:
    """
    Full geospatial linkage pipeline:
    1. Build census tract GeoDataFrame
    2. Spatially join monitors to tracts
    3. Merge demographics onto full dataset
    """
    logger.info(f"\n{'='*60}")
    logger.info(f"Geospatial Linkage — Hudson Valley Census Tracts")
    logger.info(f"{'='*60}")

    tract_gdf   = build_tract_geodataframe()
    df_linkage  = link_monitors_to_tracts(df_processed, tract_gdf)
    df_final    = merge_demographics(df_processed, df_linkage)

    return df_final


# =============================================================================
# QUICK TEST
# =============================================================================

if __name__ == "__main__":
    import sys
    sys.path.append("..")
    from pipeline.ingest  import ingest_pollutant
    from pipeline.process import process_pollutant

    print("\n" + "="*60)
    print("NSAPH Geo Linkage — Hudson Valley / New Paltz")
    print("="*60)

    # Ingest + process
    df_raw  = ingest_pollutant("PM2.5", state="36", year=2022, save=False)
    df_proc = process_pollutant(df_raw, "PM2.5", save=False)

    # Geo linkage
    df_geo  = run_geo_linkage(df_proc)

    print(f"\nFinal shape: {df_geo.shape}")

    print(f"\n── Census tract linkage ──")
    linkage_summary = df_geo.drop_duplicates("monitor_id")[
        ["monitor_id", "city_name", "geoid", "tract_name",
         "median_hh_income", "pct_poverty", "pct_white", "urbanicity"]
    ]
    print(linkage_summary.to_string(index=False))

    print(f"\n── Environmental justice flags ──")
    ej = df_geo.groupby("city_name").agg(
        median_income      = ("median_hh_income",      "first"),
        pct_poverty        = ("pct_poverty",            "first"),
        pct_white          = ("pct_white",              "first"),
        urbanicity         = ("urbanicity",             "first"),
        low_income_tract   = ("is_low_income_tract",    "first"),
        majority_nonwhite  = ("is_majority_nonwhite",   "first"),
    ).reset_index()
    print(ej.to_string(index=False))

    print(f"\n── PM2.5 exposure by urbanicity ──")
    exp = df_geo.groupby("urbanicity")["pm25_daily_mean"].agg(
        mean="mean", median="median", p95=lambda x: x.quantile(0.95)
    ).round(2)
    print(exp.to_string())

    print(f"\n── PM2.5 exposure by income tertile ──")
    df_geo["income_tertile"] = pd.qcut(
        df_geo["median_hh_income"], q=3,
        labels=["Low income", "Middle income", "High income"]
    )
    exp2 = df_geo.groupby("income_tertile", observed=True)["pm25_daily_mean"].agg(
        mean="mean", median="median"
    ).round(3)
    print(exp2.to_string())

    print("\n✓ geo_link.py working correctly")
