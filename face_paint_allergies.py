"""Conservative staff-only text matching against published face-paint formulas.

Source: Colart UK, Snazaroo Face Paints Product Safety Information Sheet,
revision 04 Nov 2025, v2.1, p.8; Snazaroo UK FAQ.
https://uk.snazaroo.com/products/classic-face-paint-black
https://uk.snazaroo.com/pages/faq

Fusion sources (checked 27 Dec 2026):
https://fusionbodyart.com/pages/safety-information
https://fusionbodyart.com/products/fusion-body-art-face-paints-prime-white-32g
https://fusionbodyart.com/blogs/face-painting-blogs/fusion-body-art-product-review-pearl-face-paint-colours

Mehron sources (checked 27 Dec 2026):
https://www.mehron.com/paradise-makeup-aq/
https://www.mehron.com/paradise-makeup-aq-prisma-blendset/
https://www.mehron.com/paradise-makeup-aq-30-color-palette/

This is a positive-match prompt, not a clinical allergy assessment. The
supplier lists pigments as "may contain"; exact contents vary by product.
Never infer that a non-match, or a negative declaration, establishes safety.
"""
import re
import unicodedata

BASE_INGREDIENTS = (
    ('Talc', ('talc',)),
    ('PEG-32', ('peg 32',)),
    ('Mica', ('mica',)),
    ('PEG-75', ('peg 75',)),
    ('PEG-8 stearate', ('peg 8 stearate', 'peg 8')),
    ('PEG-75 lanolin', ('peg 75 lanolin', 'lanolin')),
    ('Glyceryl stearate', ('glyceryl stearate',)),
    ('Propylene glycol', ('propylene glycol',)),
    ('Sodium chloride', ('sodium chloride',)),
    ('Water', ('aqua', 'water', 'eau')),
    ('Aluminium hydroxide', ('aluminium hydroxide', 'aluminum hydroxide')),
    ('Sodium isostearoyl lactylate', ('sodium isostearoyl lactylate',)),
    ('Glyceryl laurate', ('glyceryl laurate',)),
    ('Phenoxyethanol', ('phenoxyethanol',)),
    ('Alumina', ('alumina',)),
    ('Ethylhexylglycerin', ('ethylhexylglycerin',)),
)
POSSIBLE_PIGMENTS = (
    ('Titanium dioxide (CI 77891)', ('titanium dioxide', 'ci 77891', '77891')),
    ('Iron oxides (CI 77491/77492/77499)', ('iron oxide', 'iron oxides', 'ci 77491', 'ci 77492', 'ci 77499', '77491', '77492', '77499')),
    ('Ultramarines (CI 77007)', ('ultramarine', 'ultramarines', 'ci 77007', '77007')),
    ('Ferric ammonium ferrocyanide (CI 77510)', ('ferric ammonium ferrocyanide', 'ci 77510', '77510')),
    ('Blue 1 Lake (CI 42090)', ('blue 1 lake', 'blue 1', 'ci 42090', '42090')),
    ('Red 6, Red 7 or Red 7 Lake (CI 15850)', ('red 6', 'red 7', 'red 7 lake', 'ci 15850', '15850')),
    ('Yellow 5 or Yellow 5 Lake (CI 19140)', ('yellow 5', 'yellow 5 lake', 'ci 19140', '19140')),
    ('Yellow 6 Lake (CI 15985)', ('yellow 6', 'yellow 6 lake', 'ci 15985', '15985')),
    ('Yellow 10 (CI 47005)', ('yellow 10', 'ci 47005', '47005')),
)
# The Fusion supplier publishes multiple formulas. Group documented base
# ingredients by range rather than implying each individual colour contains them.
FUSION_PRIME_BASE = (
    ('Calcium carbonate', ('calcium carbonate',)),
    ('Acacia Senegal gum', ('acacia senegal gum', 'acacia gum', 'gum arabic')),
    ('Glycerin', ('glycerin', 'glycerine', 'glycerol')),
    ('Polyvinylpyrrolidone', ('polyvinylpyrrolidone', 'pvp')),
    ('PEG-32', ('peg 32',)),
    ('Water', ('aqua', 'water', 'eau')),
)
FUSION_PEARL_BASE = tuple(item for item in FUSION_PRIME_BASE if item[0] not in ('Polyvinylpyrrolidone','PEG-32')) + (
    ('Paraffin', ('paraffin', 'paraffin wax')),
    ('Petrolatum', ('petrolatum', 'petroleum jelly')),
    ('Stearyl alcohol', ('stearyl alcohol',)),
    ('Sodium benzoate', ('sodium benzoate',)),
    ('Dextrin', ('dextrin',)),
    ('Disodium EDTA', ('disodium edta',)),
    ('Phenoxyethanol', ('phenoxyethanol',)),
    ('Ethylhexylglycerin', ('ethylhexylglycerin',)),
)
FUSION_PRIME_PIGMENTS = (
    ('Iron oxides (CI 77491)', ('iron oxide', 'iron oxides', 'ci 77491', '77491')),
    ('Titanium dioxide (CI 77891)', ('titanium dioxide', 'ci 77891', '77891')),
    ('Yellow 5 (CI 19140)', ('yellow 5', 'ci 19140', '19140')),
    ('Red 40 (CI 16035)', ('red 40', 'ci 16035', '16035')),
    ('Blue 1 (CI 42090)', ('blue 1', 'ci 42090', '42090')),
    ('Ultramarines (CI 77007)', ('ultramarines', 'ultramarine', 'ci 77007', '77007')),
    ('Red 7 (CI 15850)', ('red 7', 'ci 15850', '15850')),
    ('Mica (CI 77019)', ('mica', 'ci 77019', '77019')),
    ('Aluminium powder (CI 77000)', ('aluminium powder', 'aluminum powder', 'ci 77000', '77000')),
)
FUSION_PEARL_PIGMENTS = (
    ('Titanium dioxide (CI 77891)', ('titanium dioxide', 'ci 77891', '77891')),
    ('Mica (CI 77019)', ('mica', 'ci 77019', '77019')),
    ('Red 6 or 7 (CI 15850:2 / 15850:1)', ('red 6', 'red 7', 'ci 15850', '15850')),
    ('Blue 1 (CI 42090:1)', ('blue 1', 'ci 42090', '42090')),
    ('Manganese violet (CI 77742)', ('manganese violet', 'ci 77742', '77742')),
    ('Yellow 6 (CI 15985:1)', ('yellow 6', 'ci 15985', '15985')),
    ('Green 5 (CI 61570)', ('green 5', 'ci 61570', '61570')),
    ('Yellow 10 (CI 47005:1)', ('yellow 10', 'ci 47005', '47005')),
    ('Zinc oxide (CI 77947)', ('zinc oxide', 'ci 77947', '77947')),
    ('Bismuth oxychloride (CI 77163)', ('bismuth oxychloride', 'ci 77163', '77163')),
)
MEHRON_AQ_BASE = (
    ('Calcium carbonate', ('calcium carbonate',)),
    ('Glycerin', ('glycerin', 'glycerine', 'glycerol')),
    ('Corn starch (Zea mays)', ('corn starch', 'cornstarch', 'corn', 'maize', 'zea mays')),
    ('PEG-8', ('peg 8',)),
    ('PEG-75', ('peg 75',)),
    ('Cetearyl alcohol (listed as Ceatearyl)', ('cetearyl alcohol', 'ceatearyl alcohol')),
    ('Decyl glucoside', ('decyl glucoside',)),
    ('Glyceryl stearate / PEG-100 stearate', ('glyceryl stearate','peg 100', 'peg 100 stearate')),
    ('Avocado oil (Persea gratissima)', ('avocado', 'avocado oil', 'persea gratissima')),
    ('Bis-PEG-15 dimethicone/IPDI copolymer', ('bis peg 15', 'peg 15', 'dimethicone', 'ipdi copolymer')),
    ('Phenoxyethanol', ('phenoxyethanol',)),
    ('Benzotriazolyl dodecyl p-cresol', ('benzotriazolyl dodecyl p cresol',)),
    ('Zinc stearate', ('zinc stearate',)),
    ('Tocopheryl acetate (vitamin E)', ('tocopheryl acetate','vitamin e')),
    ('Iodopropynyl (as listed by Mehron)', ('iodopropynyl',)),
    ('Cocoa seed butter (Theobroma cacao)', ('cocoa','cacao','cocoa butter','theobroma cacao')),
    ('Tris(tetramethylhydroxypiperidinol) citrate', ('tris tetramethylhydroxypiperidinol citrate','tetramethylhydroxypiperidinol')),
    ('Disodium EDTA', ('disodium edta',)),
    ('Butylene glycol', ('butylene glycol',)),
    ('Aloe barbadensis leaf juice', ('aloe','aloe vera','aloe barbadensis')),
    ('Rice seed protein (Oryza sativa)', ('rice','rice protein','oryza sativa')),
    ('Water', ('water','aqua','eau')),
    ('Fragrance (parfum)', ('fragrance','parfum','perfume')),
    ('Cucumber fruit extract (Cucumis sativus)', ('cucumber','cucumis sativus')),
    ('Chamomile flower extract (Chamomilla recutita)', ('chamomile','camomile','chamomilla recutita','matricaria')),
    ('Lemongrass leaf extract (Cymbopogon schoenanthus)', ('lemongrass','lemon grass','cymbopogon schoenanthus')),
    ('Comfrey leaf extract (Symphytum officinale)', ('comfrey','symphytum officinale')),
    ('Ginseng root extract (Panax ginseng)', ('ginseng','panax ginseng')),
    ('Coumarin', ('coumarin',)),
    ('Limonene', ('limonene',)),
)
MEHRON_METALLIC_EXTRA = (
    ('Mica', ('mica',)),
    ('Synthetic fluorphlogopite', ('synthetic fluorphlogopite',)),
    ('Aluminium', ('aluminium','aluminum')),
    ('Tin oxide', ('tin oxide',)),
    ('Ferric ferrocyanide', ('ferric ferrocyanide',)),
    ('Silica', ('silica',)),
)
MEHRON_AQ_PIGMENTS_COMMON = (
    ('Titanium dioxide (CI 77891)', ('titanium dioxide','ci 77891','77891')),
    ('Chromium hydroxide green (CI 77289)', ('chromium hydroxide green','ci 77289','77289')),
    ('Chromium oxide green (CI 77288)', ('chromium oxide green','ci 77288','77288')),
    ('Yellow 5 Lake (CI 19140)', ('yellow 5','ci 19140','19140')),
    ('Red 6 or 7 (CI 15850)', ('red 6','red 7','ci 15850','15850')),
    ('Blue 1 Lake (CI 42090)', ('blue 1','ci 42090','42090')),
    ('Ultramarine blue (CI 77007)', ('ultramarine','ultramarines','ci 77007','77007')),
    ('Iron oxides (CI 77491/77492/77499)', ('iron oxide','iron oxides','ci 77491','ci 77492','ci 77499','77491','77492','77499')),
)
MEHRON_AQ_PIGMENTS = MEHRON_AQ_PIGMENTS_COMMON + (
    ('Red 27 or 28 (CI 45410)', ('red 27','red 28','ci 45410','45410')),
    ('Red 21 or 22 (CI 45380)', ('red 21','red 22','ci 45380','45380')),
    ('Violet 2 (CI 60730)', ('violet 2','ci 60730','60730')),
    ('Red 36 (CI 12085)', ('red 36','ci 12085','12085')),
    ('Yellow 10 (CI 47005)', ('yellow 10','ci 47005','47005')),
    ('Manganese violet (CI 77742)', ('manganese violet','ci 77742','77742')),
)

RANGES = (
    ('Snazaroo face paints', BASE_INGREDIENTS, POSSIBLE_PIGMENTS),
    ('Fusion Body Art Prime / Acacia gum formula', FUSION_PRIME_BASE, FUSION_PRIME_PIGMENTS),
    ('Fusion Body Art Pearl / paraffin formula', FUSION_PEARL_BASE, FUSION_PEARL_PIGMENTS),
    ('Fusion Body Art FX (not a cosmetic product)', FUSION_PRIME_BASE, FUSION_PRIME_PIGMENTS + (
        ('Fluorescent pigments (specific formulation not disclosed)', ('fluorescent pigment','fluorescent pigments','neon pigment','neon pigments')),
    )),
    ('Mehron Paradise AQ matte / Prisma', MEHRON_AQ_BASE, MEHRON_AQ_PIGMENTS),
    ('Mehron Paradise AQ silver / gold', MEHRON_AQ_BASE + MEHRON_METALLIC_EXTRA, MEHRON_AQ_PIGMENTS_COMMON),
)

def _normalise(value):
    value = unicodedata.normalize('NFKC', value).casefold()
    value = re.sub(r'\b(ci|peg)(?=\d)', r'\1 ', value)
    return re.sub(r'[^a-z0-9]+', ' ', value).strip()

def _contains(text, term):
    return bool(re.search(r'(?<![a-z0-9])' + re.escape(term) + r'(?![a-z0-9])', text))

def ingredient_review(details):
    """Return only potential matches and supplier cautions, without clearance."""
    text = _normalise(details or '')
    matches = []
    for name, base, pigments in RANGES:
        listed = [label for label, terms in base if any(_contains(text, t) for t in terms)]
        possible = [label for label, terms in pigments if any(_contains(text, t) for t in terms)]
        if listed or possible:
            matches.append({'range': name, 'listed': listed, 'possible': possible})
    cautions = []
    # Generic PEG is not an exact ingredient designation: ask staff to review the entire PEG group.
    if re.search(r'(?<![a-z0-9])peg(?!\s+\d)(?![a-z0-9])', text) or _contains(text, 'polyethylene glycol'):
        cautions.append('PEG family declared: review all PEG-containing ingredients with the supplier.')
    if _contains(text, 'latex'):
        cautions.append('Latex: Snazaroo cannot guarantee its products are latex-free.')
    if any(_contains(text, word) for word in ('nut', 'nuts', 'peanut', 'peanuts', 'tree nut', 'tree nuts')):
        cautions.append('Nuts: Snazaroo cannot substantiate a nut-free claim.')
    return {'matches': matches, 'cautions': cautions}


def waiver_review_level(participants):
    """Return an aggregate instruction only, never names or health details.

    The result applies to the current successful submission. 'none' means
    no allergies were declared, not that the person or products are safe.
    """
    review_required = False
    for person in participants:
        if person.allergy_status == 'yes':
            review_required = True
            review = ingredient_review(person.allergy_details)
            if review['matches']:
                return 'match'
        elif person.allergy_status != 'no':
            review_required = True
    return 'review' if review_required else 'none'
