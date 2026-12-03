"""FOPS-36: sample layouts for the configurable partners (XAA, Diamond) and the feed catalogue."""
import yaml
from pathlib import Path
L = Path("app/fileops/layouts")
H = lambda n: {"code": "H", "name": "Header", "match_start": 0, "match_value": "H", "match_len": 1, "length": n, "fields": [
    {"name": "rec", "start": 0, "length": 1}, {"name": "file_date", "start": 1, "length": 8, "type": "date", "date_format": "CCYYMMDD", "required": True},
    {"name": "interface", "start": 9, "length": 12}, {"name": "seq", "start": 21, "length": 4, "type": "numeric"}]}
fixed = {"code": "XAA-SAMPLE-fixed", "kind": "fixed", "encoding": "ascii", "record_format": "LF", "record_length": 60, "version": 1,
         "trailer": {"record": "T", "count_field": "count", "amount_field": "total", "amount_source": "amount"},
         "records": [H(60),
                     {"code": "D", "name": "Detail", "match_start": 0, "match_value": "D", "match_len": 1, "length": 60, "fields": [
                         {"name": "rec", "start": 0, "length": 1}, {"name": "ref", "start": 1, "length": 24, "required": True, "target": "reference"}, {"name": "kind", "start": 25, "length": 14},
                         {"name": "amount", "start": 39, "length": 15, "type": "numeric", "scale": 2, "required": True, "target": "amount"}, {"name": "status", "start": 54, "length": 6}]},
                     {"code": "T", "name": "Trailer", "match_start": 0, "match_value": "T", "match_len": 1, "length": 60, "fields": [
                         {"name": "rec", "start": 0, "length": 1}, {"name": "count", "start": 1, "length": 8, "type": "numeric"}, {"name": "total", "start": 9, "length": 15, "type": "numeric", "scale": 2}]}]}
(L / "XAA-SAMPLE-fixed.yaml").write_text(yaml.safe_dump(fixed, sort_keys=False), encoding="utf-8")
csv = {"code": "DIAMOND-SAMPLE-csv", "kind": "delimited", "encoding": "ascii", "record_format": "LF", "delimiter": ",", "header_rows": 1, "version": 1, "trailer": None,
       "records": [{"code": "D", "name": "Detail", "fields": [
           {"name": "ref", "index": 0, "required": True, "target": "reference"}, {"name": "kind", "index": 1}, {"name": "amount", "index": 2, "type": "amount", "required": True, "target": "amount"}, {"name": "status", "index": 3}]}]}
(L / "DIAMOND-SAMPLE-csv.yaml").write_text(yaml.safe_dump(csv, sort_keys=False), encoding="utf-8")
feeds = {"feeds": [
    {"code": "FEED-XAA-ACCOUNTS", "name": "XAA account list", "partner": "XAA", "source": "accounts", "layout": "XAA-SAMPLE-fixed", "file_name": "XAA_ACCOUNTS_{yyyymmdd}.dat",
     "note": "Sample. Replace the layout with the one XAA sends once the format is agreed."},
    {"code": "FEED-DIAMOND-PAYMENTS", "name": "Diamond payments today", "partner": "DIAMOND", "source": "payments_today", "layout": "DIAMOND-SAMPLE-csv", "file_name": "DIAMOND_PAYMENTS_{yyyymmdd}.csv",
     "note": "Sample. Change the source or layout in SAM under maker-checker."}]}
Path("app/fileops/feeds.yaml").write_text("# FOPS-36: reusable feeds for partners whose formats are not fixed yet. A workflow with the extract 'feed' builds the file; the schedule, destination and approval live on the workflow.\n" + yaml.safe_dump(feeds, sort_keys=False), encoding="utf-8")
