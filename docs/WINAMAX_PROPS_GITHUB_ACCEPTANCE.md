# NHL PRO — Mission de validation Winamax sur GitHub

## Instruction de mission

> Applique le ZIP `NHLPRO_FIX_POUR_IA.zip`, lance un run, et vérifie la checklist `04_CHECKLIST_ACCEPTATION.md` : compteurs réels dans le JSON publié et réponses brutes conservées en artefacts. Si quelque chose coince, récupère et transmets les artefacts du run fautif.

Cette mission doit être exécutée sur une branche dédiée, sans déployer Cloudflare pendant les essais.

## Source de vérité

Le dossier `NHLPRO_FIX_POUR_IA/` fourni par le mainteneur est la référence :
- `00_LISEZ-MOI_EN_PREMIER.md`
- `01_VERDICTS_HYPOTHESES_ET_CAUSE.md`
- `02_PROTOCOLE_OBLIGATOIRE.md`
- `03_PARSING_ET_FORMAT_JSON.md`
- `04_CHECKLIST_ACCEPTATION.md`
- `code_reference/collector_reference.py`
- `tests/test_nhlpro_ref.py`, `tests/live_test_ref.py`
- `fixtures/` et `preuves/`

Ne pas réinventer le protocole et ne pas revenir aux hypothèses déjà réfutées dans le dossier. En particulier, les marchés joueurs sont publiés dans une fenêtre prematch ; un catalogue sans props ne signifie pas automatiquement un défaut de parsing.

## Exigences de validation

1. Intégrer le collecteur de référence et les tests/fixtures dans le dépôt, en respectant le schéma consommé par l'application.
2. Préserver les données valides précédentes lorsqu'un match échoue ou passe en live ; isoler chaque match pour qu'un échec ne bloque pas les autres.
3. Ne jamais fabriquer une cote et ne jamais remplacer une passe ou un point par un marché Buteur.
4. Exécuter les tests offline : les deux fixtures prématch doivent donner exactement 36 sélections pour chacun des six marchés :
   - 1, 2 et 3 passes décisives (marketId 9267) ;
   - 1, 2 et 3 points (marketId 969).
5. Exécuter trois sessions live fraîches et consécutives sur des matchs réellement dans la fenêtre prematch. Chaque session doit confirmer les six marchés ; si le match n'est pas dans la fenêtre, classifier explicitement le résultat au lieu de déclarer un faux échec.
6. Lancer le workflow GitHub Actions de collecte sans publication Cloudflare.
7. Vérifier le JSON réellement généré et publié par le workflow : compteurs par match et par marché, statut explicite, horodatage `fetched_at` récent. Un workflow vert avec des compteurs nuls ne vaut pas validation.
8. Conserver les réponses brutes `raw_match_<id>.json` pour chaque match tenté et les joindre aux artefacts GitHub Actions, même si le run échoue.
9. Si un test ou le run échoue, ne pas masquer l'erreur : fournir l'URL du run, les logs du job, le JSON global produit, les compteurs `raw_bets`/marché et les fichiers bruts du ou des matchs fautifs.

## Statuts attendus par match

- `available` : les six marchés sont présents.
- `props_not_published_yet` : match à plus d'environ 24 h, props pas encore publiées.
- `live_props_removed` : match commencé, props retirées ; conserver le snapshot prematch.
- `collection_failed_kept_previous` : collecte en erreur, snapshot précédent conservé.
- `collection_failed_no_previous` : collecte en erreur sans snapshot antérieur.
- `partial_missing:...` : réponse reçue dans la fenêtre prematch mais un ou plusieurs marchés manquent ; examiner impérativement le brut.

## Livrable attendu

Un rapport factuel indiquant chaque point de la checklist `04_CHECKLIST_ACCEPTATION.md` comme PASS / FAIL / BLOCKED, avec preuves. Si BLOCKED/FAIL, joindre les artefacts plutôt que spéculer sur la cause.

**Interdiction de déployer Cloudflare** tant que les tests offline, les trois sessions live et la validation bout-en-bout du JSON et des artefacts ne sont pas tous verts.
