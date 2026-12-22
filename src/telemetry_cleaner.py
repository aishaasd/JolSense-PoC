import hashlib
import io
import zipfile
from pathlib import Path

import pandas as pd


def clean_kit(path):
    audit, windows, hashes = [], [], set()
    with zipfile.ZipFile(path) as outer:
        nested = [x for x in outer.namelist() if x.endswith("OBD-II-Dataset.zip")]
        kit = zipfile.ZipFile(io.BytesIO(outer.read(nested[0]))) if nested else outer
        for member in sorted(kit.namelist()):
            if not member.lower().endswith(".csv"):
                continue
            raw = kit.read(member)
            digest = hashlib.sha256(raw).hexdigest()
            name = Path(member).name
            rec = dict(file=name, sha256=digest)
            if digest in hashes or "messfehler" in name.lower():
                audit.append(
                    dict(
                        rec,
                        status="duplicate_file"
                        if digest in hashes
                        else "measurement_error_in_filename",
                    )
                )
                continue
            hashes.add(digest)
            d = pd.read_csv(
                io.BytesIO(raw),
                encoding="utf-8-sig",
                encoding_errors="replace",
                low_memory=False,
            )
            prefix = {
                "time": "Time",
                "coolant_c": "Engine Coolant Temperature",
                "rpm": "Engine RPM",
                "speed_kmh": "Vehicle Speed Sensor",
            }
            cols = {next(c for c in d if c.startswith(p)): k for k, p in prefix.items()}
            d = d[list(cols)].rename(columns=cols)
            n = len(d)
            d["time"] = pd.to_timedelta(
                d.time.astype(str).where(
                    d.time.astype(str).str.fullmatch(
                        r"\d{2}:\d{2}:\d{2}(?:\.\d+)?", na=False
                    )
                ),
                errors="coerce",
            )
            for c in ["coolant_c", "rpm", "speed_kmh"]:
                d[c] = pd.to_numeric(d[c], errors="coerce")
            d = d[
                d.time.lt(pd.Timedelta(days=1))
                & d.coolant_c.between(-40, 150)
                & d.rpm.between(0, 9000)
                & d.speed_kmh.between(0, 250)
            ]
            eligible = len(d)
            d = d.drop_duplicates("time", keep=False).sort_values("time")
            rec.update(
                status="screened",
                raw_rows=n,
                valid_rows=eligible,
                clean_rows=len(d),
                duplicate_timestamp_rows=eligible - len(d),
            )
            audit.append(rec)
            if d.empty:
                continue
            elapsed = (d.time - d.time.iloc[0]).dt.total_seconds()
            for index, g in d.groupby((elapsed // 30).astype(int)):
                active = g[g.rpm >= 500]
                if (
                    len(active) < 20
                    or (active.time.iloc[-1] - active.time.iloc[0]).total_seconds() < 20
                ):
                    continue
                temp = float(active.coolant_c.median())
                # Separated operating-state bands, not OEM thresholds or fault labels.
                if temp <= 45 and active.coolant_c.max() <= 50:
                    state = "cold"
                elif (
                    80 <= temp <= 105
                    and active.coolant_c.min() >= 75
                    and active.coolant_c.max() <= 110
                ):
                    state = "warm"
                else:
                    continue
                windows.append(
                    dict(
                        file=name,
                        file_sha256=digest,
                        recording_date=name[:10],
                        window_index=index,
                        start=str(active.time.iloc[0]),
                        end=str(active.time.iloc[-1]),
                        samples=len(active),
                        coolant_c=temp,
                        coolant_min_c=float(active.coolant_c.min()),
                        coolant_max_c=float(active.coolant_c.max()),
                        rpm_median=float(active.rpm.median()),
                        speed_kmh_median=float(active.speed_kmh.median()),
                        state=state,
                    )
                )
    return pd.DataFrame(audit), pd.DataFrame(windows)
