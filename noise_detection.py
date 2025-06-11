import pandas as pd
import numpy as np
import random
from sklearn.cluster import KMeans
import matplotlib.pyplot as plt
import seaborn as sns
import folium

# Step 1: Generate simulated dataset
locations = [f"Zone_{i}" for i in range(1, 101)]
noise_levels = [random.randint(40, 100) for _ in range(100)]
latitudes = [random.uniform(10.75, 10.85) for _ in range(100)]
longitudes = [random.uniform(78.65, 78.75) for _ in range(100)]

df = pd.DataFrame({
    'Location': locations,
    'Decibel': noise_levels,
    'Latitude': latitudes,
    'Longitude': longitudes
})

# Save dataset
df.to_csv("noise_data.csv", index=False)
print("✅ noise_data.csv created.")

# Step 2: Load and inspect data
df = pd.read_csv("noise_data.csv")

# Step 3: Apply KMeans clustering
X = df[['Decibel']]
kmeans = KMeans(n_clusters=3, random_state=0)
df['Cluster'] = kmeans.fit_predict(X)

# Step 4: Map cluster to zone names
cluster_avgs = df.groupby('Cluster')['Decibel'].mean().sort_values()
zone_labels = {
    cluster_avgs.index[0]: 'Green (Quiet)',
    cluster_avgs.index[1]: 'Yellow (Moderate)',
    cluster_avgs.index[2]: 'Red (Noisy)'
}
df['Zone'] = df['Cluster'].map(zone_labels)

# Step 5: Show count of each zone
print("\nZone Summary:")
print(df['Zone'].value_counts())

# Step 6: Plot bar chart
sns.set(style="whitegrid")
plt.figure(figsize=(7, 5))
sns.countplot(x='Zone', data=df, palette='Set2')
plt.title("Count of Locations by Noise Zone")
plt.tight_layout()
plt.savefig("zone_chart.png")
plt.show()

# Step 7: Create interactive map
m = folium.Map(location=[df['Latitude'].mean(), df['Longitude'].mean()], zoom_start=13)
zone_colors = {
    'Green (Quiet)': 'green',
    'Yellow (Moderate)': 'orange',
    'Red (Noisy)': 'red'
}

for _, row in df.iterrows():
    folium.CircleMarker(
        location=[row['Latitude'], row['Longitude']],
        radius=5,
        popup=f"{row['Location']} - {row['Zone']} ({row['Decibel']} dB)",
        color=zone_colors[row['Zone']],
        fill=True,
        fill_opacity=0.7
    ).add_to(m)

m.save("zone_map.html")
print("✅ Interactive zone_map.html created.")
