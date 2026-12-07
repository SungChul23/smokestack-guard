import pytest
from src.bins import BIN_NAMES, bin_of

# 경계값: 하한은 포함, 상한은 미포함
@pytest.mark.parametrize("ratio, name", [(0.0, "small"), (0.0099, "small"), (0.01, "medium"),
                                           (0.0999, "medium"), (0.10, "large"), (1.0, "large")])
def test_bin_boundaries(ratio, name):
    assert bin_of(ratio) == name

def test_bin_names_and_negative():
    assert BIN_NAMES == ("small", "medium", "large")
    with pytest.raises(ValueError):
        bin_of(-0.1)