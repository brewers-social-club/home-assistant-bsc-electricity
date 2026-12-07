# Validation — 7 décembre 2026

- Version 0.2.0 : 84 tests réussis — 27 tests du moteur, 28 tests de logique de configuration, 9 tests du coordinateur et 20 tests du calendrier.
- Syntaxe Python, fichiers JSON et exemple YAML vérifiés.
- Tests du moteur exécutés sans Home Assistant.
- Tests de configuration et du coordinateur exécutés avec des doubles minimaux des interfaces Home Assistant.
- Frontières horaires et saisonnières, changements d'heure Europe/Paris, validation des créneaux et compatibilité des configurations 0.1.0 vérifiés.
- Les tests du coordinateur confirment que le calendrier ne réaffecte jamais les consommations des quatre index et qu'une perte de source TIC ne déclenche aucune bascule automatique.
- Aucune instance Home Assistant réelle n'a été exécutée dans cet environnement.
- Raccordement aux entités, correspondance EASD/périodes et sélection dans le tableau Énergie à vérifier sur l'installation du local.

Commande reproductible depuis le dossier extrait : `python3 -m unittest discover -s tests -v`.
