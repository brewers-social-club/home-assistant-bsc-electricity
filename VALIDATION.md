# Validation — 7 décembre 2026

- 49 tests réussis : 27 tests du moteur, 19 tests de logique de configuration et 3 tests du coordinateur.
- Syntaxe Python, fichiers JSON et exemple YAML vérifiés.
- Tests du moteur exécutés sans Home Assistant.
- Tests de configuration et du coordinateur exécutés avec des doubles minimaux des interfaces Home Assistant.
- Aucune instance Home Assistant réelle n'a été exécutée dans cet environnement.
- Raccordement aux entités, correspondance EASD/périodes et sélection dans le tableau Énergie à vérifier sur l'installation du local.

Commande reproductible depuis le dossier extrait : `python3 -m unittest discover -s tests -v`.
