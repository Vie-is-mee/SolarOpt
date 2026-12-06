# Data Card — D1 RoofSimBench (roofsim_v1)

- **Manifest SHA-256:** `f3277fe63692fac5a0d3e631b3534dfd87ae8c0afac8e080a8667e2cfda261b4`
- **Seed:** `20261206` (NumPy PCG64)
- **Origin:** 100% synthetic (NOT real surveyed rooftops; NEVER substitute for field measurements)
- **D1 Geometry Families:** 48 across 6 strata (8 each): `rect_rotated_convex`, `concave_l_u`, `holes_multipart`, `obstacle_dense`, `mixed_faces_mounts`, `edge_budget_infeasible`.
- **Family-Disjoint Splits:** `train_smoke`=8, `dev`=16 (total dev=24), `test_id`=16, `test_ood`=8.
- **D5 Exact Small Oracle Cases (`n <= 18`):** 12 (3 hand-solved controls incl. A=9/B=6/C=6 counterexample + 9 seeded multi-grid overlapping instances).
- **Hard Negatives (`eligible=False`):** 4 intentional invalid-topology/contract fixtures.
- **Split Counts:** `{"dev": 20, "oracle_small": 12, "test_id": 16, "test_ood": 8, "train_smoke": 8}`
- **Strata Counts:** `{"concave_l_u": 8, "edge_budget_infeasible": 8, "hand_solved_control": 3, "hard_negative": 4, "holes_multipart": 8, "mixed_faces_mounts": 8, "obstacle_dense": 8, "rect_rotated_convex": 8, "seeded_small_conflict_graph": 9}`
