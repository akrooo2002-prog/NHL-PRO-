# Winamax NHL — récupération des marchés joueurs et buteurs

Ce document couvre les six seuils de passes/points ainsi que les marchés de buteurs individuels, combinés et par période. Il accompagne `winamax_collector.py`, `scripts/refresh.py` et `tests/test_winamax_collector.py`.

## Marchés à récupérer

| Marché | marketId | betType | specialBetValue |
|---|---:|---:|---|
| 1 passe ou plus | 9267 | 6366 | total=1 |
| 2 passes ou plus | 9267 | 6366 | total=2 |
| 3 passes ou plus | 9267 | 6366 | total=3 |
| 1 point ou plus | 969 | 3174 | total=1 |
| 2 points ou plus | 969 | 3174 | total=2 |
| 3 points ou plus | 969 | 3174 | total=3 |

La source de vérité des seuils passe/point est le couple `marketId + specialBetValue`. Les libellés `betTypeName` / `betTitle` servent de secours. Le marché Buteur (`marketId=968`) ne doit jamais être converti en passe ou en point.

## Autres marchés joueurs à conserver

Le parseur historique `_rows_from_catalog` doit continuer à récupérer les marchés ci-dessous en plus des six seuils dédiés. Ils ne doivent pas être perdus lors de la fusion avec `winamax_collector.parse` :

| Marché Winamax | Données attendues |
|---|---|
| Buteur | Joueur et cote individuelle |
| Duo buteurs | Combinaison de deux joueurs et chacune des lignes de cote proposées |
| Trio buteurs | Combinaison de trois joueurs et chacune des lignes de cote proposées |
| Double chance buteur | Combinaison « joueur A ou joueur B » et cote |
| Triple chance buteur | Combinaison de trois joueurs et cote |
| Chaque joueur marque | Combinaison de joueurs et cote |
| Buteur et son équipe gagne | Joueur et cote |
| Buteur lors d'un tiers-temps | Joueur, équipe, tiers-temps et cote |
| 2 buts ou plus / 3 buts ou plus | Joueur et seuil correspondant |

Les libellés de seuils 1+, 2+ et 3+ passes et points sont tous obligatoires. Les seuils 1+ sont déjà inclus dans les six marchés canoniques ci-dessus. Pour les duos/trios, ne pas réduire les lignes proposées à une seule cote : conserver chaque outcome et son `bet_id`, son `market_id`, sa sélection et son prix.

Une sélection doit être reliée à son issue Winamax et à sa cote dans `odds`. Si la cote est absente ou non numérique, la sélection est exclue ; aucune cote n'est estimée. Les identifiants peuvent arriver en chaîne ou en nombre : normaliser avant toute comparaison ou fusion.

## Diagnostic : les marchés ont une fenêtre de publication

Les réponses brutes et les essais du dossier de diagnostic fourni le 30/12/2026 établissent les ordres de grandeur suivants :

| Situation du match | Réponse typique | Interprétation |
|---|---:|---|
| Début dans plus d'environ 24 h | ~42 bets | Props joueurs pas encore publiées |
| Début dans moins d'environ 24 h, match non commencé | ~106 bets | Les six marchés sont présents (36 joueurs par marché dans les captures) |
| Match commencé / terminé | ~62 bets | Props joueurs retirées par Winamax |

Ces valeurs sont des repères diagnostiques, pas des seuils universels. Le catalogue d'environ 42 bets peut encore apparaître juste sous la limite des 24 h : ne pas utiliser cette limite horaire seule. Si les six compteurs sont tous à zéro et que le catalogue contient entre 30 et 50 bets, classer le match `props_not_published_yet`. Un catalogue d'environ 106 bets avec des marchés manquants relève en revanche de `partial_missing`. Toujours examiner les compteurs du match et son horaire.

Les essais du dossier fourni ont réfuté les hypothèses « plusieurs deltas corrélés incomplets » et « simple délai d'initialisation », et ont confirmé le parsing sur les fixtures prématch. La cause principale des faux diagnostics était la fenêtre de publication, aggravée par l'absence de traces brutes et par les anciens traitements tout-ou-rien.

## Protocole de collecte

1. Ouvrir Chromium/Playwright sur `https://www.winamax.fr/paris-sportifs/`, sans UA artificiellement surchargé.
2. Instrumenter `window.WebSocket` avant la navigation et attendre qu'un socket soit réellement `OPEN` (readyState 1), avec un délai borné. Un sleep fixe ne doit jamais être l'unique garde-fou.
3. Si la page renvoie HTTP 403, arrêter et consigner le refus. Ne pas contourner les contrôles d'accès, ne pas faire de rotation d'IP et ne pas falsifier de session.
4. Demander le catalogue NHL via `tournament:142`, puis appeler `match:<matchId>` séparément pour chaque match.
5. Corréler les réponses avec leur `requestId`. Fusionner les objets par identifiant si plusieurs trames corrélées arrivent ; terminer après 2 secondes sans nouvelle trame corrélée, avec un timeout global borné.
6. Sauvegarder la réponse brute de chaque match dans `raw_runs/raw_match_<id>.json`, puis logger `raw_bets`, les six compteurs et le statut.
7. Isoler les erreurs par match. Un match en échec ne doit pas bloquer les autres ni effacer leurs données valides.
8. Conserver le snapshot précédent lorsque les props ont disparu au passage en live ou lorsqu'une collecte échoue. Inclure `kept_previous_fetched_at` et un statut explicite.
9. Publier le JSON global même si certains matchs ont un statut d'échec, dès lors qu'il existe des données valides à conserver.

Ne pas multiplier les retries sur la même route sans preuve d'un nouveau problème de session. Ne jamais présenter des lignes Buteur comme des lignes passeur/pointeur.

## Statuts attendus

- `available` : les six marchés sont présents et tarifés.
- `props_not_published_yet` : match futur avec catalogue pré-publication (environ 30 à 50 bets, aucun des six marchés), ou match à plus de 24 h.
- `live_props_removed` : match commencé, props retirées ; snapshot précédent conservé si disponible.
- `partial_missing:<marchés>` : catalogue joueur déjà présent, mais un ou plusieurs des six marchés attendus manquent ; ne pas appliquer ce statut à un catalogue pré-publication de 30 à 50 bets.
- `collection_failed_kept_previous` : collecte en échec, snapshot précédent conservé.
- `collection_failed_no_previous` : collecte en échec sans snapshot antérieur.

## Contrôle obligatoire avant validation

### Hors ligne
```bash
python tests/test_winamax_collector.py
```
Le test de fusion doit couvrir les identifiants `marketId` / `betId` sous forme numérique et textuelle. Une même sélection présente dans le parseur historique et dans le parseur dédié ne doit apparaître qu'une fois. Ajouter une fixture de catalogue contenant un Buteur, un Duo Buteurs, un Trio Buteurs et les six seuils passe/point ; vérifier que les lignes historiques Duo/Trio survivent à la fusion.

Le dossier de diagnostic fourni contient aussi des fixtures Winamax réelles prématch et live, ainsi qu'un test offline de référence : les deux fixtures prématch donnent 36 sélections pour chacun des six marchés ; la fixture live donne zéro prop passe/point sans inventer de sélection. Le test offline de ce dossier a été exécuté localement et a passé ses cinq contrôles.

### Live et bout en bout
- Effectuer trois sessions fraîches consécutives sur un match prématch où les props sont ouvertes.
- À chaque essai, exiger `markets_status=available` et au moins 20 sélections sur chacun des six marchés (36 attendues sur les captures de référence).
- Vérifier les compteurs dans `data/winamax_nhl_odds.json`, pas seulement dans les logs.
- Vérifier que les artefacts Actions contiennent les bruts de tous les matchs tentés.
- Vérifier le JSON commité puis servi, avec des `fetched_at` récents.
- Vérifier que l'application affiche les six seuils passe/point, les duos/trios buteurs et les autres marchés historiques présents dans le catalogue, sans perte à la fusion.
- Vérifier qu'un passage ultérieur en live conserve le snapshot prématch.
- N'autoriser Cloudflare Pages qu'après réussite des tests, de la construction statique et des contrôles de données.

Un workflow vert sans compteurs réels, ou un JSON contenant uniquement des buteurs, ne constitue pas une validation.
