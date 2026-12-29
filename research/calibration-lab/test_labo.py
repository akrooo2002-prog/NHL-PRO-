"""Tests du labo : pas de fuite du futur, issues de match, calibrations."""
import unittest

import labo


def match(i, jour, home, away, buts, gardiens=None, type_fin="REG"):
    """buts : suite de 'h' / 'a' dans l'ordre où ils sont marqués."""
    return {"id": i, "date": jour, "season": 20252026, "home": home, "away": away,
            "hs": buts.count("h"), "as": buts.count("a"), "fin": type_fin,
            "buts": buts, "gardiens": gardiens or {}}


class Labo(unittest.TestCase):
    def test_issues(self):
        o = labo.issues(match(1, "2025-10-01", "BOS", "MTL", "hhhaaaa", type_fin="OT"))
        self.assertEqual(o["ml_h"], 0)
        self.assertEqual(o["wmx_h"], 1)      # a mené de 3 puis perdu : payé quand même
        self.assertEqual(o["wmx_a"], 0)      # gagne en prolongation seulement
        self.assertEqual(o["o55"], 1)
        self.assertEqual(o["o65"], 1)

    def test_tirs_au_but_comptent_un_but(self):
        g = match(1, "2025-10-01", "BOS", "MTL", "hhaa", type_fin="SO")
        g["hs"] = 3
        o = labo.issues(g)
        self.assertEqual((o["ml_h"], o["o55"]), (1, 0))

    def test_aucune_fuite_du_futur(self):
        jeux = [match(1, "2025-10-01", "BOS", "MTL", "hhhh"),
                match(2, "2025-10-03", "BOS", "MTL", "aaaaaaaa")]
        f = labo.caracteristiques(jeux)
        self.assertEqual(f[0]["home"]["gp"], 0)
        self.assertEqual(f[1]["home"]["gp"], 1)
        self.assertEqual(f[1]["home"]["gf"], 4.0)
        self.assertEqual(f[1]["home"]["ga"], 0.0)
        modifie = [jeux[0], match(2, "2025-10-03", "BOS", "MTL", "h")]
        self.assertEqual(labo.caracteristiques(modifie)[1]["home"], f[1]["home"])

    def test_isotonique_monotone(self):
        ps = [.1, .2, .3, .4, .5, .6] * 50
        ys = [0, 1, 0, 0, 1, 1] * 50
        noeuds = labo.fit_iso(list(zip(ps, ys)))
        v = [labo.appliquer_iso(p, noeuds) for p in (.05, .15, .35, .55, .9)]
        self.assertEqual(v, sorted(v))

    def test_platt_corrige_la_surestimation(self):
        lignes = [(.8, 1)] * 60 + [(.8, 0)] * 40 + [(.4, 1)] * 25 + [(.4, 0)] * 75
        a, b = labo.fit_platt(lignes)
        self.assertAlmostEqual(labo.appliquer_platt(.8, a, b), .6, delta=.03)
        self.assertAlmostEqual(labo.appliquer_platt(.4, a, b), .25, delta=.03)


class Forme(unittest.TestCase):
    def test_meme_calcul_au_labo_et_sur_le_site(self):
        import engine
        import labo4
        hist = [(i % 2, i % 3 == 0, i % 5, 15.0, "2026-10-01") for i in range(26)]
        tot = [26] + [sum(x[k] for x in hist) for k in range(3)]
        site = engine.traits_forme(tot, [x[:3] for x in reversed(hist)])
        for a, b in zip(labo4.forme(hist, tot)[0], site):
            self.assertAlmostEqual(a, b)


if __name__ == "__main__":
    unittest.main()


class Glace(unittest.TestCase):
    def test_superiorite(self):
        import labo3
        self.assertTrue(labo3.superiorite("1451", "h"))    # 5 contre 4 pour le domicile
        self.assertFalse(labo3.superiorite("1451", "a"))
        self.assertFalse(labo3.superiorite("0651", "a"))   # gardien sorti : pas une supériorité
        self.assertFalse(labo3.superiorite("1551", "h"))
        self.assertAlmostEqual(labo3.en_minutes("18:30"), 18.5)
