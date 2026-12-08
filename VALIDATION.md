# Validation — 8 décembre 2026

- Version 0.2.1 : 84 tests isolés réussis — 27 tests du moteur, 28 tests de logique de configuration, 9 tests du coordinateur et 20 tests du calendrier.
- 4 tests supplémentaires réussis avec les véritables composants de Home Assistant, sur les versions 2026.11.0 et 2026.12.0, sous Python 3.14.10.
- Défaut de saisie des prix reproduit avant correction : `NumberSelector` rejetait le pas `0.00001`, provoquant une erreur lors du passage de la correspondance des index aux prix. Le pas `"any"` accepte les cinq décimales sans arrondi.
- Les tests Home Assistant vérifient les sélecteurs, la sérialisation du formulaire pour l'interface, la transition vers les prix dans la configuration et les options, et la conservation des montants à cinq décimales.
- Syntaxe Python, fichiers JSON et exemple YAML vérifiés.
- Tests du moteur exécutés sans Home Assistant.
- Tests isolés de logique de configuration et du coordinateur exécutés avec des doubles minimaux des interfaces Home Assistant.
- Frontières horaires et saisonnières, changements d'heure Europe/Paris, validation des créneaux et compatibilité des configurations 0.1.0 vérifiés.
- Les tests du coordinateur confirment que le calendrier ne réaffecte jamais les consommations des quatre index et qu'une perte de source TIC ne déclenche aucune bascule automatique.
- Les tests Home Assistant ne lancent pas de serveur et ne couvrent pas le cycle de vie complet de l'intégration ni un navigateur réel.
- Raccordement aux entités, correspondance EASD/périodes et sélection dans le tableau Énergie à vérifier sur l'installation du local.

Commandes reproductibles depuis le dossier extrait :

```bash
python3 -m unittest discover -s tests -v
```

Dans un environnement virtuel Python 3.14 avec la version de Home Assistant à vérifier :

```bash
python -m pip install "homeassistant==2026.12.0"
python -m unittest discover -s tests_ha -v
```
