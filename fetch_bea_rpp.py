"""Fetch BEA state Regional Price Parities (table SARPP) -> bea_rpp_raw.json.
Reads the API key from 'BEA KEY.txt' (git-ignored). Never prints the key.
Usage: python fetch_bea_rpp.py [year]   (default 2025)
"""
import json, re, sys, urllib.parse, urllib.request
year = sys.argv[1] if len(sys.argv) > 1 else "2025"
txt = open("BEA KEY.txt", encoding="utf-8-sig").read()
m = re.search(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}", txt)
if not m:
    sys.exit("No API key found in BEA KEY.txt")
key = m.group(0)
def call(**p):
    base = {"UserID": key, "ResultFormat": "JSON", "datasetname": "Regional"}
    base.update(p)
    try:
        raw = urllib.request.urlopen("https://apps.bea.gov/api/data?" + urllib.parse.urlencode(base), timeout=60).read().decode()
    except Exception as e:
        sys.exit("Request failed: " + str(e).replace(key, "***"))
    return json.loads(raw).get("BEAAPI", {})

def err(b):
    e = b.get("Error") or b.get("Results", {}).get("Error")
    return json.dumps(e).replace(key, "***")[:500] if e else None

# 1) find the RPP table name
b = call(method="GetParameterValues", ParameterName="TableName")
tabs = [t for t in b.get("Results", {}).get("ParamValue", []) if "RPP" in t.get("Key", "").upper() or "PRICE PARIT" in t.get("Desc", "").upper()]
print("RPP tables:", tabs)
if not tabs:
    sys.exit("Could not list tables: " + str(err(b)))
table = "SARPP"  # state-level table (MARPP = metro areas)
# 2) its line codes
b = call(method="GetParameterValuesFiltered", TargetParameter="LineCode", TableName=table)
lines = b.get("Results", {}).get("ParamValue", [])
print("Lines:", [(l.get("Key"), l.get("Desc")) for l in lines])
# 3) data: one call per line code (LineCode=ALL only allows a single geography)
rows = []
for l in lines:
    lc = l["Key"]
    b = call(method="GetData", TableName=table, LineCode=lc, GeoFips="STATE", Year=year)
    got = b.get("Results", {}).get("Data")
    if not got:
        print("Line", lc, "year", year, "unavailable:", err(b), "- trying LAST5")
        b = call(method="GetData", TableName=table, LineCode=lc, GeoFips="STATE", Year="LAST5")
        got = b.get("Results", {}).get("Data")
    if not got:
        sys.exit("No data for line %s. Error: %s" % (lc, err(b)))
    rows += got
json.dump({"table": table, "lines": lines, "rows": rows}, open("bea_rpp_raw.json", "w"), indent=1)
print(len(rows), "rows written to bea_rpp_raw.json (table %s)" % table)
print("years:", sorted({r.get("TimePeriod") for r in rows}))
for r in rows[:4]:
    print(r.get("GeoName"), "|", r.get("Code"), "|", r.get("TimePeriod"), "|", r.get("DataValue"))
