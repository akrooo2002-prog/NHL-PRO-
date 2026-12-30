# Audit technique et statistique NHL PRO — 30/12/2026

## Périmètre observé

- Collecte et schéma de données : `fetch_pronos.py`, nouveau `nhl_stats_collector.py`.
- Calculs joueur et match : `engine.py`.
- Interface et calculs côté navigateur : `app.html`.
- Bot : `worker/telegram.js`.
- Publication statique : `build_static.py`, workflow de rafraîchissement.
- Vérification historique : `data/verifs.json`, `audit_calibration.py`, `calibration_audit.py`, `backtest_engine.py`.

## Résumé

La migration retire le chemin saisonnier historique `api-web/club-stats` et utilise les rapports officiels Stats REST/Cayenne `skater/summary`, `skater/realtime`, `goalie/summary`, `team/summary`. Les patineurs sont fusionnés par `playerId`, et la collecte échoue si les comptes ou les identifiants summary/realtime ne concordent pas.

Le schéma historique attendu par le moteur est conservé. Les alias NHL officiels `ppGoals`, `ppPoints`, `evGoals`, `shGoals` sont mappés explicitement. Les valeurs de TOI restent en secondes. Les pourcentages équipe Stats REST sont des ratios (0–1) : ne pas les multiplier par 100 sans vérifier l'unité attendue par le consommateur.

## Défauts et risques corrigés dans cette branche

1. **Cotes Winamax points non affichées** : le JSON du dépôt contient les six marchés joueurs et des sélections 1+ point (exemple vérifié : Matthew Schaefer, match Winamax 72910124, 1,42). La carte combinait mal les cotes déjà attachées au joueur et le catalogue de secours. La branche fusionne les deux, déduplique et conserve le filtrage match/joueur/marché exact. Les noms abrégés ne sont acceptés que si le joueur est identifié sans ambiguïté.
2. **Queue de Poisson instable** : l'ancienne formule `1 - CDF` pouvait arrondir à zéro des événements rares. Elle est remplacée par une somme directe de la queue pour `lambda < k`, et le complément de CDF dans la zone non rare. Correctif Python + Worker, avec tests dédiés.
3. **Source NHL** : remplacement du collecteur saisonnier par Stats REST officiel et ajout d'un collecteur indépendant pour snapshots, rapports, game logs et agrégations play-by-play.

## Statistiques officielles nouvelles à exploiter

### Preuve réelle de disponibilité (run V2 du 30/12/2026)

Le premier run officiel a retourné 837 patineurs (summary et realtime parfaitement alignés), 87 gardiens, 32 équipes, 32 classements, 100 game logs et 50 rapports V2 sur 50. Les rapports ont été conservés dans l'artefact GitHub Actions `nhl-official-reports-v2-52829466017`. Le contrôle PBP de ce run était encore désactivé par un branchement manquant dans le collecteur ; ce chemin a été réparé et est maintenant exigé par le workflow suivant.

Exemples de champs effectivement présents dans les rapports :
- `skater/timeonice` : `evTimeOnIcePerGame`, `ppTimeOnIcePerGame`, `shTimeOnIcePerGame`, `timeOnIcePerShift`.
- `skater/powerplay` : `ppPointsPer60`, `ppGoalsPer60`, `ppShotsPer60`, `ppShootingPct`, `ppTimeOnIcePctPerGame`.
- `skater/scoringRates` : `pointsPer605v5`, `primaryAssistsPer605v5`, `onIceShootingPct5v5`, `satPct`, `offensiveZoneStartPct5v5`.
- `skater/puckPossessions` : `individualShotsForPer60`, `individualSatForPer60`, `goalsPct`, `offensiveZoneStartRatio`.
- `goalie/daysrest` : `savePctDaysRest0/1/2/3/4Plus` et les volumes associés.
- `goalie/savesByStrength` : `evSavePct`, `ppSavePct`, `shSavePct` et tirs/arrêts par situation.
- `team/daysbetweengames` : lignes par nombre de jours de repos, avec `goalsForPerGame`, `goalsAgainstPerGame`, `powerPlayPct`, `penaltyKillPct`, `shotDifferentialPerGame`.
- `team/goalsforbystrength` / `goalsagainstbystrength` : buts 5v5, 5v4, 4v5, 3v3 et buts cage vide.

**Attention unités :** les rapports ne partagent pas tous la même unité de temps. Dans le snapshot vérifié, `evTimeOnIcePerGame` est en secondes, tandis que `ppTimeOnIcePerGame` est fourni sous une échelle en minutes pour certains rapports. Les ratios PP/PK sont de 0 à 1. Toute normalisation doit être explicite et testée avant d'ajouter ces variables au modèle.

### Priorité 1 — directement utiles aux marchés buteur / passeur / pointeur

- `skater/timeonice` : temps à 5v5, PP et SH selon les champs retournés. Le modèle utilise actuellement le TOI total et les buts PP ; isoler le temps PP devrait mieux mesurer l'exposition aux situations de but.
- `skater/powerplay` et `skater/scoringRates` : production et taux par temps de jeu en supériorité. Construire des variables PP par 60 minutes plutôt que d'utiliser uniquement le volume saisonnier.
- `skater/shottype` et `skater/summaryshooting` : répartition des tirs et efficacité par type. Peut aider à distinguer le volume de tirs de la qualité de profil de tir ; ce n'est pas un xG officiel.
- `skater/goalsForAgainst` : contexte on-ice, à régresser fortement pour limiter l'effet des coéquipiers et de l'adversaire.
- Game logs : forme glissante 3/5/10/20 matchs, minutes et production PP. Les 25 logs actuellement collectés couvrent la fenêtre de forme du modèle.

### Priorité 2 — contexte gardien et équipe

- `goalie/advanced`, `goalie/daysrest`, `goalie/savesByStrength`, `goalie/startedVsRelieved` : charge, repos, performance par situation et distinction partant/relève.
- `team/daysbetweengames` : repos réel et fatigue, plus fin que le simple indicateur back-to-back.
- `team/goalsforbystrength`, `team/goalsagainstbystrength`, `team/powerplay`, `team/penaltykill`, `team/faceoffpercentages`, `team/leadingtrailing` : défense et production par situation, unités spéciales et état du score.
- `skater/faceoffpercentages` : utile surtout pour les centres et l'analyse de possession, pas comme prédicteur isolé de points.

### Priorité 3 — props physiques et contrôle de possession

- `skater/realtime` : hits, blocked shots, giveaways, takeaways.
- Boxscores play-by-play : hits, tirs manqués, tirs bloqués, tentatives, mises au jeu, pénalités et gardien impliqué, par joueur et par match.
- Ces variables ouvrent la voie à des marchés tirs / hits / blocks si NHL PRO les ajoute plus tard. Elles ne doivent pas être injectées artificiellement dans les marchés points sans preuve hors échantillon.

## Ce qui n'est PAS fourni par la NHL officielle

- Pas de xG officiel joueur/équipe.
- Pas de note joueur propriétaire, momentum Sofascore, ni tracking porteur NHL EDGE public.
- Les coordonnées de tirs du play-by-play peuvent permettre de construire un xG maison, mais ce serait un modèle NHL PRO distinct, à entraîner et valider chronologiquement ; ne pas l'étiqueter « xG officiel ».

## Audit des calculs actuels

- Le cœur joueur utilise des taux saisonniers buts / passes / tirs, une régression vers la saison précédente, le TOI total, la production PP, le gardien adverse, domicile, B2B et forme récente 3/5/20.
- La forme est bayésienne et bornée ; elle ne doit pas être renforcée sans backtest.
- Les probabilités actives des marchés 2+/3+ but et point sont produites par `seuils_markets` : queue de Poisson mélangée à 50 % avec `BASE_SEUIL`, puis facteur de marché. Les coefficients correspondants présents dans `MODELE_JOUEUR` semblent écrasés par cet appel et sont probablement du code mort ; ne pas les réentraîner sans vérifier le chemin d'exécution.
- L'ancien calcul de valeur Winamax recalculait indépendamment la queue de Poisson pour les buts et points, au lieu de reprendre la probabilité finale réellement affichée par `seuils_markets`. La branche aligne désormais l'EV sur `doubleButeur`, `tripleButeur`, `doublePointeur`, `triplePointeur`. Les seuils de passes 2+/3+ restent calculés par Poisson faute de modèle dédié.
- Le Worker Telegram recalcule ces seuils après adaptation au gardien avec la même formule Poisson + `BASE_SEUIL`, ce qui est cohérent avec le moteur pour ses probabilités adaptées.
- Les corrections de calibration sont volontairement limitées aux familles approuvées. Ne pas activer Platt sur buteur/passeur/pointeur tant que l'historique brut versionné n'offre pas assez d'observations indépendantes.
- Les résultats de picks d'un même match sont corrélés ; les intervalles et splits doivent être regroupés par match/journée, pas traités comme des lignes indépendantes.
- Les snapshots doivent garder `modelVersion`, `rawProb`, `baseProb`, heure de calcul, cote disponible, gardien confirmé/probable, statut de lineup et version des données.

## Limites de validation connues

- L'audit historique du 18/12/2026 comptait 1 378 vérifications, mais aucune ne contenait `modelVersion`, `rawProb` ou `baseProb`. Elles ne doivent pas entraîner la calibration.
- Le replay joueur historique identifie lui-même un biais : l'univers des candidats provient du boxscore final. Il ne prouve donc pas une performance pré-match complète ; les lineups/absences et gardiens historiques ne sont pas reconstruits.
- La validation complète doit être walk-forward par date, avec rosters pré-match, gardien connu à l'heure de la prédiction, cotes disponibles à cet instant et métriques Brier, log-loss, calibration par tranche, ROI/CLV seulement si les cotes horodatées sont fiables.

## Ordre recommandé pour les améliorations du modèle

1. Valider la collecte et la fraîcheur sur plusieurs runs réels, puis comparer les IDs et totaux NHL.
2. Conserver les 50 rapports en artefacts hebdomadaires et les game logs / boxscores avec leurs timestamps.
3. Créer un jeu de features horodaté avant-match, sans fuite d'information du match final.
4. Ajouter une feature à la fois (PP TOI, rest goalie, days-rest team, shot type, on-ice rates).
5. Comparer à la baseline actuelle sur des saisons chronologiques distinctes et par marché ; mesurer Brier, log-loss, calibration et intervalles bootstrap groupés par match.
6. N'activer une nouvelle formule que si le gain est stable sur plusieurs fenêtres hors échantillon et ne dégrade pas les autres marchés.

**Décision d'audit :** la source officielle offre beaucoup plus de variables exploitables, mais la meilleure amélioration immédiate est la fiabilité et la traçabilité. Les variables avancées sont à intégrer progressivement, pas toutes à la fois.
