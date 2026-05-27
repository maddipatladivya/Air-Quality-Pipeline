
#API Settings
EPA_AQS_BASE_URL = "https://aqs.epa.gov/data/api"
EPA_EMAIL        = ""   # replace after registration
EPA_API_KEY      = ""        # replace after key arrives

#Mock Mode
MOCK_MODE = True # for synthetic data testing without real data

# --- Pollutants to collect ---
# PM2.5 = 88101, Ozone = 44201, NO2 = 42602
POLLUTANTS = {
    "PM2.5": "88101",
    "Ozone": "44201",
    "NO2":   "42602",
}

# --- Geographic scope ---
# Focused on Hudson Valley / New Paltz region — Ulster & surrounding counties
# (Albany — regional transport corridor)
TARGET_STATES  = ["36"]           # New York only
TARGET_COUNTIES = {

    "Orange":   "071",
    "Albany":   "001",
}

# --- Time range ---
START_YEAR = 2022
END_YEAR   = 2025

# --- Paths ---
RAW_DATA_DIR       = "data/raw"
PROCESSED_DATA_DIR = "data/processed"
METADATA_DIR       = "metadata"
AUDIT_DB_PATH      = "scheduler/audit.db"
