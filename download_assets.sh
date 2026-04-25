#!/usr/bin/env bash
# Download HDRI sky maps and a sample drone model for the dataset generator.
# All HDRIs are from Polyhaven (CC0 license).
set -euo pipefail

HDRI_DIR="hdri"
MODEL_DIR="models"

mkdir -p "$HDRI_DIR" "$MODEL_DIR"

echo "=== Downloading 4K HDRI sky maps from Polyhaven ==="
HDRI_URLS=(
    "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k/kloofendal_48d_partly_cloudy_4k.hdr"
    "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k/evening_road_01_puresky_4k.hdr"
    "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k/kiara_1_dawn_4k.hdr"
    "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k/mud_road_4k.hdr"
    "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k/drakensberg_solitary_mountain_4k.hdr"
    "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k/syferfontein_18d_clear_4k.hdr"
    "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k/table_mountain_1_4k.hdr"
    "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k/qwantani_sunrise_4k.hdr"
    "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k/cloud_layers_4k.hdr"
    "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k/bell_park_dawn_4k.hdr"
    "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k/furry_clouds_4k.hdr"
    "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k/grasslands_sunset_4k.hdr"
    "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k/hausdorf_clear_sky_4k.hdr"
)

for url in "${HDRI_URLS[@]}"; do
    filename=$(basename "$url")
    if [ -f "$HDRI_DIR/$filename" ]; then
        echo "  [skip] $filename (already exists)"
    else
        echo "  [download] $filename ..."
        wget -q --show-progress -O "$HDRI_DIR/$filename" "$url"
    fi
done

echo ""
echo "=== HDRI download complete ==="
echo "  $(ls "$HDRI_DIR"/*.hdr 2>/dev/null | wc -l) HDRI files in $HDRI_DIR/"
echo ""
echo "=== Drone model ==="
echo "  Please download a .glb drone model manually and place it in $MODEL_DIR/"
echo "  Recommended sources:"
echo "    - https://sketchfab.com (search 'drone', filter 'Downloadable')"
echo "    - https://www.turbosquid.com"
echo "    - https://free3d.com"
echo ""
echo "  Example:"
echo "    mv ~/Downloads/dji_mavic_3.glb $MODEL_DIR/"
echo ""
echo "Done. Run the generator with:"
echo "  blender --background --python render_cycles.py -- \\"
echo "      --model $MODEL_DIR/<your_model>.glb \\"
echo "      --hdri-dir $HDRI_DIR \\"
echo "      --output output/dataset \\"
echo "      --num 500"
