import unittest

from caspartu.eyedropper import to_hex


class ToHex(unittest.TestCase):
    def test_converts_unit_floats(self):
        self.assertEqual(to_hex((0.0, 0.4588, 0.6863)), "#0075af")
        self.assertEqual(to_hex((1, 1, 1)), "#ffffff")

    def test_clamps_out_of_range_values(self):
        self.assertEqual(to_hex((-0.5, 2.0, 0.5)), "#00ff80")


if __name__ == "__main__":
    unittest.main()
