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
    player={"doubleButeur":{"prob":0.071},"tripleButeur":{"prob":0.012},
            "doublePointeur":{"prob":0.24},"triplePointeur":{"prob":0.08},
            "lambda":{"g":0.9,"a":0.7,"pts":1.4}}
    assert engine.probabilite_seuil_winamax(player,"2 buts ou plus") == 0.071
    assert engine.probabilite_seuil_winamax(player,"3 buts ou plus") == 0.012
    assert engine.probabilite_seuil_winamax(player,"2 points ou plus") == 0.24
    assert engine.probabilite_seuil_winamax(player,"3 points ou plus") == 0.08
    assert abs(engine.probabilite_seuil_winamax(player,"2 passes ou plus") - engine.poisson_geq(0.7,2)) < 1e-15

if __name__=="__main__":
    test_rare_poisson_tail()
    print("Poisson rare-tail PASS")
