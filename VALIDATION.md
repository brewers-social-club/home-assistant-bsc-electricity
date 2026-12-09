# Validation — 9 décembre 2026

## Version 0.5.0

- **182 tests Python isolés réussis**, dont 21 tests du journal/prorata d'abonnement et 12 tests de raccordement aux vues. Les formules et montants cumulés existants sont conservés.
- **72 tests réussis avec Home Assistant 2026.12.0**, dont 20 tests de l'API des périodes et les 12 tests du chargement de la carte. Les droits de lecture de l'abonnement sont contrôlés avant la copie du journal et après les traitements asynchrones.
- **24 tests JavaScript réussis** : total avec abonnement par défaut, série distincte, sous-total de consommation inchangé, abonnement seul si la consommation manque, distinction zéro/null, périodes futures/non suivies et option de consommation seule.
- Le scénario **Chromium** passe sur téléphone/ordinateur, en clair/sombre et dans les trois vues. Les captures ont été relues : l'abonnement et le total combiné apparaissent ensemble dans le tableau, y compris sur téléphone. Les scénarios de remplacement du registre frontend et de doubles imports restent valides.
- Prorata vérifié pour les mois de longueur différente, février bissextile, les jours de 23/25 heures, les frontières de mois et changements de prix en cours d'heure. Les trois vues s'arrêtent à la dernière heure terminée à :06.
- Migration vérifiée : anciens cumuls intacts, historique antérieur au journal indisponible, vrai début d'abonnement indépendant d'un ancien relevé TIC, reprise après redémarrage avec l'ancien montant pour l'intervalle écoulé.
- Les requêtes utilisent des copies indépendantes et ne modifient pas le cumul. Les montants non représentables restent indisponibles et ne deviennent ni zéro ni `Infinity`.
- La matrice GitHub Actions est configurée pour Home Assistant 2026.11.0 et 2026.12.0, les validations HACS/hassfest et les scénarios navigateur.

Les tests utilisent les composants Home Assistant et un serveur HTTP réel pour la carte, mais n'accèdent pas à l'instance ou au compteur du local. Les scénarios navigateur utilisent des données de démonstration ; ils ne prouvent pas que l'historique ancien d'un utilisateur est complet.

## Version 0.4.1 — validation locale du correctif ensuite inclus en 0.5.0

- **140 tests Python isolés réussis** ; aucun changement du moteur de calcul.
- **61 tests réussis avec Home Assistant 2026.12.0**, dont **12 tests de chargement de la carte**. Les véritables collections Lovelace vérifient l'enregistrement, la reprise de données persistées dans un nouvel objet simulant un redémarrage, la mise à jour de version, le dédoublonnage limité à notre URL, les appels concurrents, le rechargement, les ressources YAML intactes et la reprise après échec.
- Un serveur **HomeAssistantHTTP réel**, démarré avec le client de test aiohttp, répond **HTTP 200** à l'adresse versionnée enregistrée. Le test contrôle le type MIME JavaScript et l'égalité exacte du contenu avec le fichier distribué.
- **18 tests JavaScript réussis**, dont les cas de module précoce, changement du registre et de la classe `HTMLElement`, signal de disponibilité officiel, doubles chargements et aperçu autonome.
- Le scénario local dans **Chromium** utilise le véritable polyfill `@webcomponents/scoped-custom-element-registry@0.0.11`. Il reproduit la perte d'un enregistrement non protégé, puis vérifie le composant corrigé avec deux chargements précoces et un chargement différé. Les imports d'une même URL et d'URLs différentes restent sans doublon. Les trois vues passent aussi sur téléphone/ordinateur, en clair/sombre, sans erreur navigateur.
- Le téléchargement standard de Chromium étant refusé dans l'environnement local, le scénario a utilisé une distribution Chromium obtenue via npm, sans modifier les dépendances de l'intégration. GitHub Actions conserve son installation Playwright standard et la même régression.
- Syntaxes Python/JavaScript, JSON, cohérence de version et absence d'erreurs de diff vérifiées. Le code officiel Home Assistant 2026.11 a été comparé pour les API Lovelace/HTTP utilisées ; cette nouvelle version n'a pas encore été exécutée dans la matrice distante GitHub Actions.

Ces vérifications ne reproduisent pas toute l'interface Home Assistant et ne se connectent pas à l'instance de l'utilisateur. La capture reçue prouve l'absence du composant côté navigateur, pas la cause précise de son échec de chargement. Un rechargement complet de la page après la fin du redémarrage reste nécessaire si un onglet a tenté de charger le module avant que sa route soit disponible.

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
npm install --no-save --ignore-scripts --package-lock=false playwright@1.62.1 @webcomponents/scoped-custom-element-registry@0.0.11
npx playwright install --with-deps chromium
node tests_js/browser-check.mjs
```

Les tests API isolent les entrées/sorties Recorder et ne lancent pas de serveur HA. Le scénario navigateur utilise une réponse API synthétique : il valide la carte et les interactions, pas le raccordement à un compteur.
