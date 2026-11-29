# ml/

Arrival-time (ETA) prediction. Reads PostgreSQL and MongoDB, writes `port_call.predicted_eta`.

## Setup (once)

A separate environment from the backend (the ML packages are large). From the project root, PowerShell:

```powershell
python -m venv ml\.venv
ml\.venv\Scripts\python -m pip install -r ml\requirements.txt
```

Needs PostgreSQL with the generated data and MongoDB with `ship_location` and `weather_log` loaded (see `data/`). Connection settings come from `backend/.env`.

## Run

```powershell
cd ml
.venv\Scripts\python -m nbconvert --to notebook --execute --inplace eta_model.ipynb   # or open it in VS Code / Jupyter
cd ..
ml\.venv\Scripts\python ml\predict_eta.py --dry-run    # show predictions
ml\.venv\Scripts\python ml\predict_eta.py              # write predicted_eta for Expected calls
```

The notebook trains the models and saves the best one to `models/eta_model.joblib` (git-ignored; re-create it by running the notebook) and its test results to `models/eta_metrics.json`.

## How it works

- **Sample:** one AIS report of a ship still outside the anchorage geofence. **Target:** hours until its actual arrival (`ata`).
- **Features:** distance to the geofence, speed (current, 1-hour average, 1-hour change), heading relative to the port, ship length/draft/type, wind and wave height at that hour, ships waiting/berthed at that moment.
- **Split:** by time. The latest 20 % of arrivals are the test set, so the model is never tested on the past.
- **Baselines:** the agent's declared ETA, and distance ÷ current speed.

## Results (test set: 43 arrivals, 3,096 reports)

| Method | Mean abs. error | Within 30 min |
|---|---|---|
| Agent ETA | 2.07 h | 14 % |
| Distance ÷ speed | 2.07 h | 23 % |
| Linear Regression | 0.32 h | 79 % |
| **Random Forest (used)** | **0.16 h (9 min)** | **98 %** |
| XGBoost | 0.19 h | 95 % |

Distance and speed carry almost all of the signal; weather and congestion have near-zero importance because the AIS **simulator** does not slow ships down in bad weather. On real AIS data the error would be larger; see the Findings section of the notebook.

## Files

| File | Contents |
|---|---|
| `eta_features.py` | loading (PostgreSQL + MongoDB) and feature engineering, shared by the notebook and the predictor |
| `eta_model.ipynb` | training, baselines, comparison, charts, findings; saves the best model |
| `predict_eta.py` | writes `predicted_eta` for Expected calls (only where `ata` is still NULL), in one transaction |
| `models/eta_metrics.json` | test results of the saved model |
