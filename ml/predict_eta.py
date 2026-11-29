"""Write ML arrival predictions to PostgreSQL (port_call.predicted_eta).

For every port call that is still Expected, take the ship's latest AIS report
from MongoDB, compute the same features the model was trained on, predict the
hours to arrival, and store  predicted_eta = report time + predicted hours.

allocate_berth() then uses predicted_eta (it prefers ata, then predicted_eta,
then the agent's eta), and the admin dashboard compares it with the agent ETA.

usage (from the project root, after running ml/eta_model.ipynb once):
    ml\\.venv\\Scripts\\python ml\\predict_eta.py            # predict and write
    ml\\.venv\\Scripts\\python ml\\predict_eta.py --dry-run  # predict, write nothing
"""
import argparse
import sys
from pathlib import Path

import joblib
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eta_features as ef  # noqa: E402

MODEL_FILE = Path(__file__).resolve().parent / "models" / "eta_model.joblib"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="print predictions without writing them")
    args = ap.parse_args()

    if not MODEL_FILE.exists():
        sys.exit(f"{MODEL_FILE} not found: run ml/eta_model.ipynb first to train and save the model.")
    bundle = joblib.load(MODEL_FILE)
    model, meta = bundle["model"], bundle["meta"]
    print(f"model: {meta['model']}, trained {meta['trained_at']} on {meta['train_calls']} arrivals")

    conn, db = ef.connect()
    s = ef.latest_samples(conn, db)
    if s.empty:
        print("no Expected calls with AIS positions")
        return

    s["hours"] = model.predict(s[meta["features"]]).clip(min=0)
    s["predicted_eta"] = s["ts"] + pd.to_timedelta(s["hours"], unit="h")
    # outside the distances seen in training the model would be extrapolating
    s["in_range"] = s["dist_edge_km"] <= meta["max_training_distance_km"]

    written = 0
    with conn:                                       # one transaction: all predictions or none
        for r in s.sort_values("dist_edge_km").itertuples():
            note = ""
            if not r.in_range:
                note = "  (skipped: farther than any ship in the training data)"
            elif not args.dry_run:
                cur = conn.execute(
                    """UPDATE port_call SET predicted_eta = %s
                       WHERE call_id = %s AND call_status = 'Expected' AND ata IS NULL""",
                    (r.predicted_eta.to_pydatetime(), int(r.call_id)))
                written += cur.rowcount
            print(f"call {int(r.call_id):>5}  {r.dist_edge_km:6.1f} km  {r.speed_kn:4.1f} kn  "
                  f"report {r.ts:%d %b %H:%M} UTC  -> +{r.hours:4.2f} h = {r.predicted_eta:%d %b %H:%M} UTC  "
                  f"(agent ETA {r.eta:%d %b %H:%M}){note}")
        if args.dry_run:
            conn.rollback()
    print(f"\n{'dry run, nothing written' if args.dry_run else f'{written} predicted_eta value(s) written'}")


if __name__ == "__main__":
    main()
