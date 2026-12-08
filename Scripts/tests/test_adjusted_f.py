"""A covariate-adjusted F converted like an unadjusted one is reported."""
import math

import pytest

import analysis_multiverse_meta as AM

Y = math.sqrt(9.0 * (2 / 50))
ROW = {"F_val": 9.0, "n1i": 50, "n2i": 50, "conversion_method": "ANCOVA F; d = sqrt(F(1/n1+1/n2))"}


def test_the_unadjusted_formula_on_an_ancova_f_is_recognised():
    assert AM.is_unadjusted_conversion_of_adjusted_f(ROW, Y)
    assert AM.is_unadjusted_conversion_of_adjusted_f(ROW, -Y)


@pytest.mark.parametrize("row, y", [
    ({**ROW, "conversion_method": "one-way ANOVA F"}, Y),     # no covariate
    (ROW, 0.31),                                             # converted some other way
    ({**ROW, "F_val": None}, Y),
    (ROW, float("nan")),
])
def test_other_rows_are_not(row, y):
    assert not AM.is_unadjusted_conversion_of_adjusted_f(row, y)
