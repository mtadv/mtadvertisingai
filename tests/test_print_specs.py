from agency_os.print_production.specs import (
    PrintSpec,
    adapt_aspect_ratio,
    preflight_report,
)


def test_a4_300dpi_pixel_dimensions():
    assert PrintSpec(210,297,dpi=300).pixel_dimensions()=={'width_px':2480,'height_px':3508}

def test_preflight_does_not_claim_ready_without_supplier_spec():
    result=preflight_report(PrintSpec(1000,500),embedded_fonts=True,linked_images_present=True,overprint_checked=True,transparency_checked=True,supplier_spec_confirmed=False)
    assert result['status']=='review_required'
    assert any('Supplier specification' in x for x in result['issues'])

def test_aspect_ratio_crop_flag():
    assert adapt_aspect_ratio(1920,1080,1080,1350)['fit']=='crop'
