# Urban Noise Pollution Zone Detection using Unsupervised Learning

## 📌 Project Overview
This project detects and visualizes noise pollution zones (Quiet, Moderate, Noisy) using K-Means clustering on decibel level data collected from various urban areas.

## 🧠 ML Concept
- **Type**: Unsupervised Learning
- **Algorithm**: KMeans Clustering
- **Input**: Sound decibel values
- **Output**: Cluster labels → mapped to Green (Quiet), Yellow (Moderate), Red (Noisy)

## 📁 Files
- `noise_data.csv`: Simulated dataset (auto-generated)
- `noise_detection.py`: ML logic, classification, and visualization
- `zone_map.html`: Colored map showing the noise zones
- `requirements.txt`: All dependencies

## ▶️ How to Run
1. Install dependencies:
## pip install -r requirements.txt
2. Run the main script:
## python noise_detection.py
3. Open `zone_map.html` to view the zone classifications.

