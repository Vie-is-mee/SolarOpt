# Data Card — D2 GeoRoof-PromptBench Synthetic (georoof_promptbench_v1)

- **Manifest SHA-256:** `8acd208a01ebcbaad0d4dc0dfabb1441cfe3951989b02ce8e5650eb4ca1d8f05`
- **Seed:** `20261207` (NumPy PCG64)
- **Origin:** Synthetic rendered overhead rooftops (NOT real drone/satellite imagery; NEVER aggregate into real accuracy claims)
- **Positive Image Families:** 24 (`dev`=8, `test_id`=12, `test_ood`=4) covering `rect`, `rotated_rect`, `l_shape`, `courtyard_hole`.
- **OOD Conditions:** low contrast, JPEG Q35–55, blur sigma 1.2–1.8 px, steeper rotations.
- **Prompt Protocols (frozen separately from gold):** `GT_BOX` (+3 px) and `JITTER_BOX` (mild & hard).
- **Negative Controls (`eligible=False` for positive IoU mean):** 2 no-roof ground/road images.
- **Split Counts:** `{"dev": 10, "test_id": 12, "test_ood": 4}`
- **Strata Counts:** `{"courtyard_hole": 6, "l_shape": 6, "negative_no_roof": 2, "rect": 6, "rotated_rect": 6}`
