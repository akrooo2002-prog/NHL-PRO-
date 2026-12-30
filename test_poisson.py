import math
import engine

def test_rare_poisson_tail():
    lam=1e-8
    expected=math.exp(-lam)*sum(lam**i/math.factorial(i) for i in range(2,12))
    got=engine.poisson_geq(lam,2)
    assert got > 0
    assert abs(got-expected)/expected < 1e-12, (got,expected)
    assert engine.poisson_geq(lam,3) > 0
    assert engine.poisson_geq(2.5,0) == 1.0

if __name__=="__main__":
    test_rare_poisson_tail()
    print("Poisson rare-tail PASS")
