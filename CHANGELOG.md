# Changelog

## 0.5.0 — 2026-12-09

L'abonnement TTC est inclus par défaut dans les vues heures, jours et mois.

- Composante **Abonnement** distincte dans les barres, légendes et tableaux ; total consommation + abonnement connu, sans répartir les frais fixes sur les équipements.
- Prorata selon les secondes réelles de chaque mois civil, avec mois de longueur différente et changements d'heure ; seuls les créneaux terminés à :06 entrent dans le graphique.
- Journal compact et persistant des montants mensuels, des fuseaux et des périodes effectivement utilisés par le cumul ; les changements de prix ne revalorisent pas le passé.
- Conservation intégrale des anciens cumuls. Leur ventilation antérieure au journal reste explicitement indisponible ; aucun ancien abonnement n'est reconstruit au tarif actuel.
- Sous-totaux connus conservés si l'une des composantes manque, couverture séparée et distinction entre zéro, période future et période non suivie.
- Droits de lecture de l'abonnement vérifiés séparément ; option de carte `include_subscription: false` pour une vue limitée à la consommation.
- Publication du correctif de chargement préparé en 0.4.1, détaillé ci-dessous. Les cartes existantes restent utilisables après mise à jour, redémarrage de Home Assistant et rechargement complet de la page.

## 0.4.1 — préparée le 2026-12-08, publiée avec 0.5.0

Fiabilisation du chargement de la carte après un redémarrage, pour l'erreur « Custom element not found: bsc-electricity-hourly-card ».

- Inscription persistante du fichier JavaScript parmi les ressources Lovelace, avec adresse versionnée, mise à jour des anciennes entrées et dédoublonnage limité à cette carte.
- Vérification de la ressource au démarrage et au rechargement de l'intégration ; le chargement normal passe par les ressources du tableau de bord.
- Ressources YAML préservées ; chargement global de secours et indication de la déclaration manuelle si nécessaire.
- Enregistrement du composant JavaScript après l'initialisation du registre Home Assistant, y compris lorsque le module est chargé très tôt.
- Tests de reprise des ressources, de réponse HTTP du fichier et de chargement dans un navigateur avec le véritable polyfill du registre.

Les cartes existantes et les calculs de consommation ne changent pas. Après l'installation et le redémarrage de Home Assistant, recharger la page ou rouvrir l'application.

## 0.4.0 — 2026-12-08

Coûts par jour et par mois, avec le détail des équipements dans la même carte.

- Boutons **Heures / Jours / Mois**, navigation par journée, mois ou année et récapitulatif des équipements sur la période.
- Option `view: daily` ou `view: monthly` pour choisir la vue initiale ; les configurations existantes restent valides.
- Addition des coûts horaires historiques, sans revalorisation au tarif actuel ; journées de 00:06 à 00:06 et changements d'heure pris en compte.
- Totaux en cours ou partiels explicitement signalés ; données absentes distinctes de zéro, couverture par équipement et écarts de mesure conservés.
- Archive locale des heures, collecte automatique et rattrapage de l'historique détaillé disponible ; conservation indépendante de la purge Recorder.
- Sources archivées avant calcul de la hiérarchie, filtrage des droits à chaque lecture et sélection manuelle indépendante du tableau Énergie.
- La comptabilité cumulée et l'abonnement restent séparés de l'archive des graphiques.

## 0.3.0 — 2026-12-08

Vue horaire des coûts et des équipements, intégrée au même dépôt.

- Carte `custom:bsc-electricity-hourly-card` chargée automatiquement, avec navigation par jour, détail au toucher et couleurs HP/HC.
- Heures terminées de XX:06 à l'heure suivante à :06 ; changements d'heure et de saison pris en compte.
- Chaque incrément entre deux relevés est affecté entièrement à l'heure couvrant la plus grande durée de cet intervalle ; égalité vers la plus récente, sans prorata.
- Reprise des appareils du tableau Énergie, sélection manuelle possible, gestion des sous-compteurs imbriqués et solde non attribué.
- Calendrier distributeur vérifiable dans tous les modes de configuration ; prix historiques par période et comptabilité Linky conservée.
- API locale en lecture seule, droits par entité vérifiés et utilisation de l'historique brut Recorder.
- Exemple de carte corrigé : l'état des données ne dépend plus d'un identifiant supposé du capteur de diagnostic.
- Tests du moteur horaire, de l'API Home Assistant et de la carte JavaScript.

## 0.2.1 — 2026-12-08

Correction de l'erreur « Unknown error occurred » lors de l'ouverture du formulaire des prix, notamment après la validation de la correspondance des quatre index.

- Les champs en €/kWh acceptent une précision libre : Home Assistant refuse les pas numériques inférieurs à 0,001, alors que les prix du contrat utilisent cinq décimales.
- Les montants, la correspondance des index et les calculs de consommation restent inchangés.
- Ajout de tests de configuration avec les véritables composants Home Assistant pour vérifier les sélecteurs, la transition vers les prix et la conservation des décimales.

## 0.2.0 — 2026-12-07

Le prix courant peut désormais être calculé à partir du calendrier distributeur lorsque le lecteur TIC n'expose pas la période active.

- Mode calendrier explicite dans les formulaires de configuration et d'options, en français et anglais.
- Débuts de saison et deux créneaux d'heures creuses par saison modifiables ; exemple initial issu du calendrier Enedis BSC.
- Horaires en Europe/Paris, changements d'heure automatiques, bornes à la minute et créneaux traversant minuit.
- Validation des dates, horaires et chevauchements ; provenance du prix visible dans les attributs des capteurs.
- Conservation du mode existant lors d'une mise à jour et absence de bascule automatique en cas de perte du capteur TIC.
- Comptabilité inchangée : les quatre index distributeur restent obligatoires et déterminent les consommations facturées, indépendamment du calendrier.

Le mode calendrier ne remplace pas un lecteur TIC standard et ne déduit pas la correspondance EASD01–EASD04. Les paramètres horaires doivent suivre les éventuelles modifications d'Enedis. Les tests isolés ne remplacent pas une validation sur le compteur du local.

## 0.1.0 — 2026-12-07

Première version publique de BSC Électricité 4 saisons.

- Calcul local des dépenses à partir des quatre index distributeur HPH/HCH/HPB/HCB.
- Formulaires de configuration et d'options en français et anglais.
- Composantes de prix, accise, TVA, CTA et abonnements modifiables.
- Lecture facultative de la période distributeur, du registre STGE ou de son index actif.
- Suivi persistant de la consommation et des frais fixes, avec reprise après interruption.
- Carte native Home Assistant pour les vues jour et mois.
- Installation depuis un dépôt personnalisé dans Marketplace et mises à jour par releases GitHub.
- 49 tests de logique ; validation HACS/Marketplace et hassfest dans GitHub Actions.

Limite de cette version initiale : le raccordement à un compteur réel et le parcours complet dans une instance Home Assistant restent à confirmer. Les taxes préremplies constituent un exemple configurable. Voir README et VALIDATION pour le périmètre détaillé.
