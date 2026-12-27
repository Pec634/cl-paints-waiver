import unittest
from face_paint_allergies import ingredient_review

def ranges(check):
    return {item['range']: item for item in check['matches']}

class IngredientMatchTest(unittest.TestCase):
    def test_listed_and_possible_are_separate(self):
        check = ranges(ingredient_review('LANOLIN; propylene-glycol; CI15850; Yellow 5'))
        snazaroo = check['Snazaroo face paints']
        self.assertEqual(snazaroo['listed'], ['PEG-75 lanolin', 'Propylene glycol'])
        self.assertIn('Red 6, Red 7 or Red 7 Lake (CI 15850)', snazaroo['possible'])
        self.assertIn('Yellow 5 or Yellow 5 Lake (CI 19140)', snazaroo['possible'])
        self.assertNotIn('PEG-75 lanolin', check['Fusion Body Art Prime / Acacia gum formula']['listed'])
    def test_supplier_cautions_are_not_confirmed_ingredients(self):
        check = ingredient_review('Nut allergy; latex')
        self.assertEqual(check['matches'], [])
        self.assertEqual(len(check['cautions']), 2)
    def test_peg_family_and_number_boundaries(self):
        self.assertTrue(ingredient_review('PEG')['cautions'])
        self.assertFalse(ingredient_review('PEG-32')['cautions'])
        self.assertEqual(ingredient_review('PEG-320')['matches'], [])
        self.assertEqual(ingredient_review('red 70')['matches'], [])
        self.assertEqual(ingredient_review('unknown allergy')['matches'], [])
    def test_fusion_and_mehron_ranges(self):
        check = ranges(ingredient_review('Gum arabic, phenoxyethanol, avocado, fragrance, CI16035'))
        self.assertIn('Acacia Senegal gum', check['Fusion Body Art Prime / Acacia gum formula']['listed'])
        self.assertIn('Red 40 (CI 16035)', check['Fusion Body Art Prime / Acacia gum formula']['possible'])
        self.assertIn('Phenoxyethanol', check['Fusion Body Art Pearl / paraffin formula']['listed'])
        self.assertIn('Avocado oil (Persea gratissima)', check['Mehron Paradise AQ matte / Prisma']['listed'])
        self.assertIn('Fragrance (parfum)', check['Mehron Paradise AQ silver / gold']['listed'])
        self.assertNotIn('Fragrance (parfum)', check['Snazaroo face paints']['listed'])

if __name__ == '__main__':
    unittest.main()
