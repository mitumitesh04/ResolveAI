def test_pipeline_fallback_is_offline_safe():
 from app.data import samples
 assert {x['id'] for x in samples()}=={'happy','potential_duplicate','split_overrun','duplicate_scanned','tax_inclusive'}
