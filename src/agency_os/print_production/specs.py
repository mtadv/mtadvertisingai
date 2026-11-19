from dataclasses import dataclass
from math import ceil

@dataclass
class PrintSpec:
    width_mm: float
    height_mm: float
    bleed_mm: float = 3.0
    safe_area_mm: float = 5.0
    dpi: int = 300
    color_space: str = 'CMYK'
    output_format: str = 'PDF/X-4'

    def pixel_dimensions(self):
        if self.width_mm <= 0 or self.height_mm <= 0 or self.dpi <= 0: raise ValueError('Dimensions and DPI must be positive')
        return {'width_px':round(self.width_mm/25.4*self.dpi),'height_px':round(self.height_mm/25.4*self.dpi)}
    def document_dimensions_mm(self):
        return {'width_mm':self.width_mm+2*self.bleed_mm,'height_mm':self.height_mm+2*self.bleed_mm}

def preflight_report(spec: PrintSpec, *, embedded_fonts: bool, linked_images_present: bool, overprint_checked: bool, transparency_checked: bool, supplier_spec_confirmed: bool):
    issues=[]
    if spec.dpi < 150: issues.append('Resolution below 150 DPI; confirm viewing distance and supplier requirements')
    if not embedded_fonts: issues.append('Fonts are not confirmed embedded or outlined')
    if not linked_images_present: issues.append('Missing or unresolved linked images')
    if not overprint_checked: issues.append('Overprint has not been checked')
    if not transparency_checked: issues.append('Transparency / flattening has not been checked against supplier workflow')
    if not supplier_spec_confirmed: issues.append('Supplier specification not confirmed: do not label export print-ready')
    return {'status':'pass' if not issues else 'review_required','trim_size_mm':[spec.width_mm,spec.height_mm],'document_size_with_bleed_mm':spec.document_dimensions_mm(),'raster_equivalent_px':spec.pixel_dimensions(),'dpi':spec.dpi,'color_space':spec.color_space,'requested_export_standard':spec.output_format,'issues':issues,'important':'This is a checklist report, not a PDF/X validator or a guarantee of print readiness.'}

def adapt_aspect_ratio(source_width: float, source_height: float, target_width: float, target_height: float):
    vals=[source_width,source_height,target_width,target_height]
    if any(v<=0 for v in vals): raise ValueError('All dimensions must be positive')
    source=source_width/source_height; target=target_width/target_height
    return {'source_aspect_ratio':round(source,5),'target_aspect_ratio':round(target,5),'fit':'crop' if source>target else 'letterbox_or_extend','requires_human_art_direction':True}
