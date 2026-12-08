# Validation — 8 décembre 2026

## Version 0.4.0

- **140 tests Python isolés réussis**, dont 26 tests de projection des équipements et de regroupement par jour/mois : tarifs historiques, montants signés, heures manquantes, périodes en cours/futures, dédoublonnage, hiérarchie, années bissextiles et jours de 23/25 heures.
- **50 tests réussis avec Home Assistant 2026.12.0**, sous Python 3.14.10, dont les nouveaux tests de sauvegarde/reprise des archives, conservation des prix, identités de sources, droits de lecture et nettoyage des tâches. Les entrées/sorties Recorder et stockage sont isolées avec des doubles de test.
- Le rattrapage après une absence de relevé de sept jours est vérifié : les jours concernés sont reprogrammés une fois ; une observation inchangée ne relance pas toute la période.
- Une erreur de démarrage de l'archive n'arrête pas le suivi des coûts existant. Les tests vérifient également l'arrêt des tâches lors d'une erreur de sauvegarde.
- **14 tests JavaScript réussis** : navigation heure/jour/mois, vues initiales YAML, totaux par équipement, périodes partielles, écarts signés et protection contre les réponses tardives d'une autre vue.
- JSON, exemples YAML, cohérence de la version, compilation Python et syntaxe JavaScript vérifiés.
- Le scénario navigateur vérifie les trois vues sur téléphone/ordinateur et dans les thèmes clair/sombre ; il produit les captures dans GitHub Actions. La matrice Home Assistant vérifie aussi la version minimale 2026.11.0.

Les tests de stockage vérifient les structures persistées et leur reprise à travers un stockage de test en mémoire ; ils ne simulent pas une panne physique de disque. Aucun test ne se connecte au compteur réel ni à l'instance Home Assistant de l'utilisateur.

## Version 0.3.0

- 114 tests Python isolés réussis : moteur de comptabilité, configuration, coordinateur, calendrier et 30 tests du calcul horaire.
- 19 tests réussis avec les véritables composants Home Assistant 2026.12.0, sous Python 3.14.10 : formulaires, autorisations, API horaire, observations Recorder, préférences Énergie et chargement automatique du module JavaScript.
- La matrice GitHub Actions exécute aussi les tests Home Assistant sur la version minimale 2026.11.0.
- 7 tests JavaScript de logique de carte réussis ; syntaxe du module vérifiée.
- Un scénario navigateur Chromium teste les thèmes clair/sombre et les tailles téléphone/ordinateur avec des données de démonstration. Les captures et son rapport sont conservés par le job `Hourly card in a real browser` dans GitHub Actions.
- Aucune connexion à un compteur réel ni à l'instance Home Assistant de l'utilisateur.

## Cas horaires vérifiés

- L'incrément 05:56 → 06:08 va entièrement dans 05:06–06:06, car 10 minutes précèdent la limite et 2 la suivent.
- En cas d'égalité, l'heure la plus récente gagne ; une heure hors du jour demandé ou encore en cours n'est pas réaffectée à une barre visible.
- Heures de 3 600 secondes, jours de 23/25 heures, limites saisonnières à minuit et révisions de prix dans l'heure.
- Le calendrier contractuel et les quatre prix historiques évitent qu'un STGE reçu à 06:06:20 décale le tarif prévu à 06:06.
- Relevés synthétiques de début d'historique distingués des observations réelles ; voisins réellement enregistrés et timestamp `last_reported` conservés, sans mesure fabriquée à l'heure de la requête.
- Compteurs en baisse, données restaurées/incomplètes, unités invalides et heures non couvertes restent des lacunes, pas des zéros.
- Coût général conservé depuis son compteur monétaire ; équipements au prix historique du créneau retenu ; aucune interpolation ni ventilation proportionnelle.
- Parents/enfants sans double comptage, enfant manquant, hiérarchie invalide, solde signé et écarts de mesure visibles.
- Droits de lecture vérifiés avant Recorder et avant réutilisation du cache ; identifiants d'équipements non autorisés masqués.

## Commandes reproductibles

```bash
python3 -m unittest discover -s tests -v
node --test tests_js/hourly-card.test.cjs
```

Dans un environnement virtuel Python 3.14 avec la version de Home Assistant à vérifier :

```bash
python -m pip install "homeassistant==2026.12.0"
python -m unittest discover -s tests_ha -v
```

Pour le navigateur, avec Node et Playwright :

```bash
npm install --no-save --ignore-scripts --package-lock=false playwright@1.62.1
npx playwright install --with-deps chromium
node tests_js/browser-check.mjs
```

Les tests API isolent les entrées/sorties Recorder et ne lancent pas de serveur HA. Le scénario navigateur utilise une réponse API synthétique : il valide la carte et les interactions, pas le raccordement à un compteur.
