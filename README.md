# BSC Électricité 4 saisons

![Icône BSC Électricité](custom_components/bsc_teleinfo_cost/brand/icon.png)

**Suivi local des coûts d'électricité pour les contrats français à quatre périodes distributeur : HPH, HCH, HPB et HCB.** Intégration open source développée pour le Brewers Social Club, utilisable avec tout lecteur TIC standard qui expose les quatre index dans Home Assistant.

Local electricity cost tracking for French four-period distributor tariffs. Configurable energy prices, taxes and standing charges; persistent accounting; French and English setup flows.

[![Ouvrir dans le Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=brewers-social-club&repository=home-assistant-bsc-electricity&category=integration)
[![Configurer dans Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=bsc_teleinfo_cost)

**Version : 0.5.0 · Home Assistant 2026.11 ou plus récent · Licence MIT.**

Le module calcule les dépenses à partir des différences entre index, conserve les montants acquis lors d'un changement de prix et suit les frais fixes séparément. Les tarifs préremplis sont **un exemple de contrat**, pas un tarif universel : adaptez toutes les composantes à votre propre facture. Le module utilise les capteurs déjà présents dans Home Assistant ; il n'accède pas au port série et ne demande aucune clé API.

## Installation rapide avec Marketplace

1. Cliquer sur **Ouvrir dans le Marketplace** ci-dessus, puis choisir votre instance Home Assistant.
2. Confirmer l'ajout du dépôt personnalisé si demandé. Une connexion GitHub peut être demandée par Marketplace pour ajouter un dépôt hors catalogue.
3. Installer l'intégration. Sur Home Assistant 2026.11+, la première installation peut ouvrir directement son formulaire de configuration.
4. Sélectionner les **quatre index distributeur** après activation du mode TIC standard, choisir la source du prix courant, puis vérifier le calendrier distributeur et les tarifs. Le calendrier sert à la vue horaire même quand le prix courant suit la TIC. Il est possible de télécharger le module avant de disposer de ces index, mais leur présence est nécessaire pour terminer sa configuration.

Si le bouton ne s'ouvre pas : **Paramètres → Marketplace → Ajouter depuis un lien**, puis coller :

```text
https://github.com/brewers-social-club/home-assistant-bsc-electricity
```

Choisir **Intégration** si le type est demandé. L'installation par lien fonctionne sans référencement dans la recherche globale du catalogue ; ce référencement relève d'une validation séparée.

Les mises à jour publiées apparaîtront dans **Paramètres → Mises à jour** ; un redémarrage peut être demandé après leur installation. [Fonctionnement officiel du Marketplace](https://www.home-assistant.io/integrations/marketplace/).

[Documentation détaillée ci-dessous](#à-vérifier-avant-linstallation) · [Dernière version](https://github.com/brewers-social-club/home-assistant-bsc-electricity/releases/latest) · [Signaler un problème](https://github.com/brewers-social-club/home-assistant-bsc-electricity/issues)

## À vérifier avant l'installation

**Le lecteur USB doit remonter les quatre index distributeur du Linky en mode TIC standard.** Ce module de calcul utilise les entités déjà présentes dans Home Assistant ; il ne communique pas directement avec le port USB.

Le nom du matériel « téléinfo USB TIC » ne suffit pas à identifier les données disponibles. Deux situations sont possibles :

| Données déjà disponibles | Suite à donner |
|---|---|
| Quatre index distributeur EASD01, EASD02, EASD03, EASD04 | Vous pouvez configurer le suivi après avoir vérifié la correspondance entre ces index et les quatre périodes. |
| Seulement BASE, HCHC/HCHP, PTEC et PAPP | Ces informations du mode historique ne suffisent pas à reconstruire avec certitude les quatre périodes d'acheminement de ce contrat. Il faut une lecture TIC standard. |

Au 7 décembre 2026, [l'intégration officielle Teleinfo de Home Assistant](https://www.home-assistant.io/integrations/teleinfo/) documente uniquement le mode historique à 1200 bauds. Un autre lecteur logiciel peut être nécessaire. Le projet [Linky TIC](https://github.com/hekmon/linkytic) décrit la lecture série du mode standard ; sa documentation présente encore ce support comme une bêta v3. Vérifiez la version effectivement installée, les capteurs exposés et la compatibilité de votre adaptateur à 9600 bauds avant de migrer. Un seul logiciel doit ouvrir le même port USB à la fois.

Le mode est visible sur l'écran « MODE TIC » du compteur. Le choix « standard » dans une intégration ne change pas à lui seul le mode du compteur : si nécessaire, demander l'activation de la sortie TIC standard au fournisseur/gestionnaire.

## 1. Les tarifs préremplis

L'exemple de contrat utilisé pour les réglages initiaux affiche des prix en **centimes d'euro par kWh** et un abonnement en **euros par mois**, hors toutes taxes (**HTT**). Les montants sont convertis en euros dans les réglages.

### Partie commune à chaque kWh

| Composante | Document, c€/kWh HTT | Configuration, €/kWh HTT |
|---|---:|---:|
| Fourniture | 10,218 | 0,10218 |
| Garanties d'origine | 0,267 | 0,00267 |
| Obligations | 1,458 | 0,01458 |
| **Total commun** | **11,943** | **0,11943** |

### Prix complets variables

| Période | Acheminement HTT | Total HTT | TTC estimé avec les taxes préremplies |
|---|---:|---:|---:|
| HPH : heures pleines, saison haute | 0,07720 €/kWh | **0,19663 €/kWh** | **0,27270 €/kWh** |
| HCH : heures creuses, saison haute | 0,04090 €/kWh | **0,16033 €/kWh** | **0,22914 €/kWh** |
| HPB : heures pleines, saison basse | 0,01710 €/kWh | **0,13653 €/kWh** | **0,20058 €/kWh** |
| HCB : heures creuses, saison basse | 0,01200 €/kWh | **0,13143 €/kWh** | **0,19446 €/kWh** |

Formules utilisées :

```text
prix HTT = fourniture + garanties d'origine + obligations + acheminement de la période
prix TTC estimé = (prix HTT + accise) × (1 + TVA / 100)
```

Les taxes initiales sont une **hypothèse de régime normal à vérifier sur la facture**, et restent modifiables : accise de **0,03062 €/kWh**, TVA de **20 %**, CTA de **15 %** sur la part fixe d'acheminement renseignée. Le contrat d'exemple donne des prix hors toutes taxes, sans préciser les taux appliqués ni une éventuelle exonération. Ces valeurs ne se mettent pas à jour automatiquement.

Références : [impots.gouv.fr, notice 2040-TIC, période du 1er août 2026 au 31 janvier 2027](https://www.impots.gouv.fr/sites/default/files/formulaires/2040-tic-sd/2026/2040-tic-sd_5322.pdf) et [Médiateur national de l'énergie, accise/CTA/TVA](https://www.energie-info.fr/fiche_pratique/cspe-ticgn-cta-tva-toutes-les-taxes-sur-ma-facture/).

### Abonnement

```text
14,08 + 11,13 = 25,21 € HTT/mois
CTA estimée = 11,13 × 15 % = 1,6695 €/mois
abonnement TTC estimé = (25,21 + 1,6695) × 1,20 = 32,2554 €/mois
```

La base de CTA est ici assimilée aux 11,13 € mensuels d'acheminement du document ; elle doit être confrontée à la facture. Les frais fixes cumulés sont répartis sur la durée réelle du mois civil dans le fuseau de Home Assistant, changements d'heure compris. Cette répartition est une convention de suivi, pas une reproduction des règles d'arrondi du fournisseur.

## 2. Comment les périodes sont reconnues

Le Linky possède un calendrier **fournisseur** et un calendrier **distributeur/TURPE** indépendants. Sur ce contrat, la fourniture est simple mais l'acheminement dépend de quatre périodes. Un libellé fournisseur « Base » peut donc être parfaitement normal.

Les consommations facturées par ce module proviennent des **quatre index distributeur**, pas d'un calendrier horaire reconstruit. Ils continuent de compter lorsque Home Assistant est arrêté. La saison et les heures creuses suivent ainsi la répartition effectuée par le compteur.

Pour le **prix du kWh en cours**, choisir un capteur de période ou le mode calendrier :

| Format dans la configuration | Entité à sélectionner |
|---|---|
| Libellé distributeur | Une entité dont l'état est HPH, HCH, HPB ou HCB. |
| STGE hexadécimal | Le registre STGE brut, par exemple une chaîne de huit caractères. Les chaînes composées uniquement de chiffres restent interprétées en hexadécimal. |
| STGE décimal | Une intégration qui expose explicitement le registre complet comme entier décimal. |
| Index distributeur 1 à 4 | Une entité qui décode déjà le numéro d'index distributeur actif. |
| Calendrier distributeur configuré (estimation) | Aucun capteur de période : renseigner les dates de saison et les horaires locaux d'heures creuses. |

STGE utilise les bits **14 et 15** pour l'index distributeur. Les bits 10 à 13 et NTARF concernent le fournisseur. Si le bit d'horloge dégradée est actif, le prix courant est indisponible. Source : [spécification TIC Enedis](https://www.enedis.fr/media/2035/download), sections relatives aux index et au registre STGE.

**La correspondance EASD01 → HPH, etc. n'est pas imposée par ce module.** L'ordre du tableau des prix ne prouve pas l'ordre des registres. Il faut la vérifier dans les données contractuelles/de comptage ou à partir des libellés et des index effectivement exposés. Les quatre affectations sont saisies explicitement.

Avec le choix « Aucun capteur de période », les dépenses cumulées fonctionnent et les quatre prix unitaires restent consultables ; le prix courant est indisponible. Choisir le mode calendrier permet de calculer ce prix sans capteur de période.

### Mode calendrier distributeur — depuis la version 0.2.0

Dans l'étape **La période d’acheminement en cours**, sélectionner **Calendrier distributeur configuré (estimation)** et laisser le capteur de période vide. L'étape suivante permet de vérifier les débuts de saison et les deux créneaux d'heures creuses de chaque saison. Les valeurs préremplies viennent du calendrier Enedis du local BSC : **ce ne sont pas des horaires universels**.

| Saison | Dates préremplies | Heures creuses préremplies | Périodes |
|---|---|---|---|
| Basse / été | 1er avril – 31 octobre | 00:06–05:06 et 15:06–18:06 | HCB dans les créneaux, HPB le reste du temps |
| Haute / hiver | 1er novembre – 31 mars | 00:06–06:06 et 14:06–16:06 | HCH dans les créneaux, HPH le reste du temps |

- Les dates de début se saisissent au format **MM-JJ** ; les horaires sont interprétés en **Europe/Paris**, quel que soit le fuseau du serveur ou de Home Assistant. Les changements d'heure légale sont gérés automatiquement et restent distincts des changements de saison tarifaire.
- Un créneau inclut son heure de début et exclut son heure de fin. Par exemple, en hiver, 14:06 est en HCH et 16:06 en HPH. **00:00–00:06 reste en heures pleines.**
- Les créneaux peuvent traverser minuit. Pour utiliser un seul créneau par saison, donner la même heure de début et de fin au second. Les chevauchements sont refusés.
- Le prix courant est recalculé toutes les 10 secondes et lors des mises à jour des capteurs. Les attributs `period_source: calendar` et `calendar_estimate: true` rendent visible son origine ; `calendar_time_zone` indique le fuseau appliqué.
- Ce mode est **un choix explicite**. Une mise à jour depuis la version 0.1.0 conserve le mode existant. Un capteur TIC sélectionné garde son rôle ; s'il devient indisponible, le module ne bascule pas silencieusement sur le calendrier.
- Les dépenses cumulées continuent d'utiliser uniquement les différences des **quatre index**. Le calendrier ne répartit pas un index global entre heures pleines et heures creuses et ne révèle pas l'ordre EASD01–EASD04. Il ne permet donc pas de terminer la configuration avec seulement les données du mode historique.

Vérifier que les horaires affichés par l'espace Enedis sont bien ceux en vigueur pour le compteur. Si Enedis les modifie, mettre les options du module à jour ; il ne consulte pas l'espace client automatiquement. Quand la période distributeur est disponible directement dans la TIC, cette source suit la programmation réelle du compteur.

Références : [Enedis, TURPE 7, saisons et quatre classes temporelles](https://www.enedis.fr/media/4717/download), [indépendance des calendriers fournisseur et distributeur](https://www.enedis.fr/media/3703/download), [réforme des heures creuses à compter du 1er décembre 2026](https://www.enedis.fr/magazine/heures-creuses-ce-qui-change-partir-du-1er-decembre-2026).

## 3. Installation manuelle

1. Décompresser l'archive.
2. Copier le dossier `custom_components/bsc_teleinfo_cost` dans le dossier de configuration Home Assistant. Sur Home Assistant OS, le chemin final doit être `/config/custom_components/bsc_teleinfo_cost/manifest.json`.
3. Redémarrer Home Assistant.
4. Ouvrir **Paramètres → Appareils et services → Ajouter une intégration** et rechercher **BSC Électricité 4 saisons**.
5. Sélectionner les quatre entités d'index : HPH, HCH, HPB, HCB. Les unités Wh, kWh et MWh sont prises en charge. Chaque index doit être sélectionné une seule fois.
6. Facultativement, sélectionner une puissance **active** en W ou kW. Ne pas sélectionner PAPP/SINSTS en VA. Laisser vide si vous ne disposez que de puissance apparente.
7. Facultativement, choisir le capteur de période distributeur/STGE et renseigner sa correspondance entre index et périodes, ou choisir le mode calendrier pour le prix courant.
8. Vérifier les dates et horaires du distributeur : la vue horaire les utilise dans tous les modes. Les valeurs proposées correspondent au local BSC, pas à tous les compteurs.
9. Vérifier et valider les composantes du contrat et les taxes.

Les réglages sont modifiables depuis l'entrée de cette intégration, via **Configurer/Options**. Le calcul commence aux index présents lors de la mise en service du module : l'historique complet du compteur n'est pas ajouté à la dépense.

Il n'y a pas de clé API, de compte externe ni de dépendance Python supplémentaire. Le lecteur téléinfo existant reste responsable de la réception des trames.

## 4. Ce qui apparaît dans Home Assistant

Les identifiants ci-dessous sont proposés pour la première installation. Home Assistant peut ajouter un suffixe s'ils existent déjà, et vous pouvez les renommer.

| Entité proposée | Contenu |
|---|---|
| `sensor.bsc_electricite_periode` | Période distributeur en cours, si disponible. |
| `sensor.bsc_electricite_prix_actuel_htt` | Prix courant HTT en €/kWh. |
| `sensor.bsc_electricite_prix_actuel_ttc` | Prix courant TTC estimé en €/kWh. |
| `sensor.bsc_electricite_prix_hph_ttc` et équivalents HCH/HPB/HCB | Les quatre prix TTC estimés ; quatre versions HTT sont également présentes. |
| `sensor.bsc_electricite_energie_suivie` | Énergie cumulée depuis le démarrage du suivi, en kWh. |
| `sensor.bsc_electricite_cout_consommation_htt` / `_ttc` | Dépense variable cumulée, sans abonnement. |
| `sensor.bsc_electricite_cout_abonnement_htt` / `_ttc` | Frais fixes cumulés depuis l'installation. |
| `sensor.bsc_electricite_cout_total_htt` / `_ttc` | Consommation et frais fixes cumulés. |
| `sensor.bsc_electricite_abonnement_mensuel_htt` / `_ttc` | Montant mensuel courant des frais fixes. |
| `sensor.bsc_electricite_cout_horaire_ttc` | Dépense théorique par heure au niveau de puissance active actuel, si une puissance W/kW et une période sont configurées. |
| `sensor.bsc_electricite_cout_horaire_moyen_ttc` | Dépense par heure déduite des kWh récents ; disponible après environ une minute, fenêtre glissante jusqu'à cinq minutes. |
| `sensor.bsc_electricite_diagnostic` | Disponibilité, anomalies d'index, informations de rattrapage. |

Les capteurs détaillés d'énergie et de coût par période existent également ; ils sont désactivés par défaut pour limiter le nombre d'entités visibles. Ils peuvent être activés depuis la fiche de l'intégration.

### Le coût par heure

Le coût instantané utilise `puissance active en kW × prix TTC du kWh`. Il ne comprend pas l'abonnement. Une valeur de 1,64 €/h signifie environ 1,64 € si cette puissance et ce tarif se maintiennent pendant une heure ; ce n'est pas une projection du reste de la journée.

Le module fonctionne même sans puissance active : son coût horaire moyen est calculé à partir des évolutions réelles des index. PAPP et SINSTS mesurent des VA, qui ne sont pas convertis automatiquement en watts. Les pompes et le groupe froid peuvent rendre cette distinction utile.

## 5. Tableau de bord Énergie et carte du local

Dans les paramètres du tableau de bord **Énergie**, ajouter une consommation réseau :

1. Énergie consommée : choisir **Énergie suivie**.
2. Pour le suivi des coûts, si votre interface le propose, choisir l'option permettant d'utiliser une **entité de coût total**, puis **Coût consommation TTC estimé** (ou sa version HTT).
3. Laisser les frais fixes séparés, ou les afficher via le capteur **Coût total TTC estimé** dans la carte fournie.

Ne pas ajouter à la fois l'énergie suivie globale et les quatre index comme des consommations distinctes : cela compterait deux fois la même énergie. Ne pas configurer en plus un calcul au prix courant si vous avez déjà sélectionné le coût cumulé.

Si votre interface Énergie ne propose pas le capteur de coût, la carte fournie fonctionne indépendamment. Les entités doivent être enregistrées par Recorder et leurs premières statistiques peuvent prendre quelques minutes.

Le fichier [`examples/carte_electricite.yaml`](examples/carte_electricite.yaml) fournit une vue complète. La carte est incluse dans l'intégration. Depuis 0.5.0, elle est inscrite automatiquement dans les ressources Lovelace gérées par l'interface ; les anciennes versions de cette ressource sont mises à jour au démarrage et au rechargement de l'intégration. Aucun second dépôt n'est nécessaire. La vue comprend :

- période et prix courant ;
- coût horaire moyen ;
- graphique en euros par heure, jour ou mois, avec détail par équipement ;
- dépenses de consommation du jour et du mois ;
- dépense totale du mois avec abonnement ;
- tableau des quatre tarifs ;
- état des données et cumuls, sans dépendance à un identifiant supposé du capteur de diagnostic.

Copier son contenu dans une carte manuelle. Adapter les identifiants si Home Assistant les a renommés. Les statistiques jour/mois proviennent des capteurs cumulatifs, avec le type `change` : [documentation de la carte Statistic](https://www.home-assistant.io/dashboards/statistic/).

### Si la carte affiche « Custom element not found » après un redémarrage

Ce message signifie que le navigateur ne dispose pas du composant `bsc-electricity-hourly-card`. La configuration `type: custom:bsc-electricity-hourly-card` reste valable. Installer **0.5.0 ou plus récent**, redémarrer Home Assistant, puis recharger complètement la page ou rouvrir l'application après le redémarrage. Il n'est pas nécessaire de recréer la carte ni de supprimer l'intégration.

Dans **Paramètres → Tableaux de bord → menu ⋮ → Ressources**, l'entrée suivante doit être de type **Module JavaScript** :

```text
/bsc_teleinfo_cost/bsc-electricity-hourly-card.js?v=0.5.0
```

En cas d'absence de cette entrée, recharger l'intégration BSC permet de réessayer son inscription. L'ouverture de cette adresse sur la même instance Home Assistant doit afficher le fichier JavaScript ; une erreur 404 indique que le fichier ou sa route n'est pas disponible, indépendamment du YAML de la carte. Si le problème persiste, joindre la version de Home Assistant, celle de BSC, l'adresse de la ressource et les éventuelles erreurs du navigateur ou des journaux BSC.

Si les ressources sont gérées explicitement en YAML (`lovelace.resource_mode: yaml`), l'intégration ne modifie pas ce fichier. Elle conserve un chargement global de secours, mais recommande de déclarer le module dans la liste `resources` existante :

```yaml
lovelace:
  resource_mode: yaml
  resources:
    - url: /bsc_teleinfo_cost/bsc-electricity-hourly-card.js?v=0.5.0
      type: module
```

Fusionner cet exemple avec la section `lovelace` existante, sans en créer une seconde. Recharger les ressources ou redémarrer Home Assistant, puis recharger la page. La procédure officielle décrit les deux modes de gestion des [ressources personnalisées](https://contributors.home-assistant.io/frontend/custom-ui/resources/).

### Coût par heure, par jour, par mois et par équipement — depuis 0.4.0

Après la mise à jour, redémarrer Home Assistant puis rouvrir le tableau de bord. Pour ajouter uniquement le graphique, coller cette configuration dans une carte manuelle :

```yaml
type: custom:bsc-electricity-hourly-card
title: Coût de l'électricité
devices: energy
```

Les équipements sont repris automatiquement dans les paramètres **Énergie → Appareils individuels**. Chaque équipement doit disposer d'un index d'énergie cumulée en Wh/kWh/MWh enregistré par Recorder. Une mesure de puissance seule ou une statistique externe sans historique brut ne suffit pas. Pour une sélection explicite, voir [`examples/carte_cout_horaire.yaml`](examples/carte_cout_horaire.yaml).

Les boutons **Heures / Jours / Mois** changent la granularité de la même carte :

| Vue | Période consultée | Chaque barre représente |
|---|---|---|
| Heures | Une journée choisie | Une heure terminée de XX:06 à l'heure suivante à :06 |
| Jours | Un mois choisi | Une journée de 00:06 à 00:06 le lendemain |
| Mois | Une année choisie | Un mois, du premier jour à 00:06 au premier jour suivant à 00:06 |

Chaque vue comporte un récapitulatif des **équipements sur la période**, en kWh et en euros, ainsi que le détail de chaque barre. Les totaux journaliers et mensuels additionnent les coûts déjà calculés aux tarifs historiques ; le tarif actuel n'est pas appliqué rétroactivement. Depuis **0.5.0**, le total affiché ajoute **l'abonnement TTC connu au prorata du temps**, identifié séparément dans les barres et le détail.

#### Abonnement inclus au prorata du temps

L'abonnement est une charge du local, affichée dans sa propre série **Abonnement**. Les lignes des équipements et **Non attribué** représentent toujours uniquement la consommation. La carte présente le sous-total de consommation, l'abonnement et leur total connu.

Pour chaque tarif d'abonnement enregistré, le calcul est : **montant mensuel TTC × secondes couvertes / secondes réelles du mois civil**. Les mois de 28, 29, 30 ou 31 jours, les changements d'heure et les révisions d'abonnement sont pris en compte. Le montant mensuel reprend les paramètres déjà utilisés par les capteurs de cumul, notamment CTA et TVA. Le calendrier du prorata conserve le fuseau configuré dans Home Assistant lors de chaque calcul du cumul.

Le graphique reste limité aux **heures terminées à :06** : l'abonnement de l'heure encore ouverte n'entre pas dans son total. Les capteurs cumulatifs continuent, eux, à évoluer toutes les dix secondes. Les journées et mois du graphique commencent à 00:06 ; un créneau qui traverse minuit le premier du mois utilise successivement les durées des deux mois civils. Une journée de changement d'heure compte 23 ou 25 heures réelles.

**Mise à jour d'une ancienne version :** les cumuls d'abonnement existants sont conservés intégralement. Comme ces versions n'enregistraient pas un journal des taux mensuels, leur ventilation passée par heure/jour/mois reste inconnue. Le nouveau journal commence au dernier point de calcul sauvegardé ; les périodes antérieures restent indiquées **Abonnement indisponible** ou **Abonnement partiel** dans la carte. Le tarif d'aujourd'hui n'est pas utilisé pour recréer artificiellement cet historique. Pour une nouvelle installation, le début de l'abonnement est enregistré séparément de la date des premières mesures TIC.

Une consommation manquante n'efface pas un abonnement connu : la carte peut afficher la charge fixe avec la mention **Consommation indisponible**, et conserve un total partiel. L'accès aux deux capteurs d'abonnement est vérifié indépendamment des droits de lecture de la consommation.

L'inclusion est activée par défaut, sans changement de YAML. Pour une carte limitée à la consommation, ajouter :

```yaml
include_subscription: false
```

La vue initiale reste **Heures**, afin de conserver les cartes existantes. Pour ouvrir directement la vue journalière ou mensuelle, ajouter respectivement `view: daily` ou `view: monthly`. Le [fichier d'exemples](examples/cartes_cout_jour_mois.yaml) fournit deux cartes prêtes à copier. Les boutons restent disponibles dans chaque carte.

Une journée ou un mois en cours affiche uniquement les heures terminées disponibles, sans extrapoler la fin de période. Une période avec des lacunes affiche un **total partiel** et sa couverture. Une absence de données reste distincte d'une consommation nulle. La couleur HC/HP et le prix unique concernent seulement les barres horaires ; une journée ou un mois additionne plusieurs tarifs.

- **Une barre par heure terminée, de XX:06 à l'heure suivante à :06**, en Europe/Paris. La journée du graphique va de 00:06 à 00:06 le lendemain. Les jours de changement d'heure comportent 23 ou 25 heures réelles ; les détails distinguent les deux occurrences de l'heure répétée.
- **Vert : heures creuses ; orange : heures pleines.** La bande tarifaire est séparée des couleurs des équipements. Toucher une barre affiche l'intervalle, le tarif historique, les kWh et les euros par équipement.
- **Règle d'affectation :** toute la consommation entre deux relevés réels va au créneau avec lequel cet intervalle a la plus grande durée en commun. En cas d'égalité, le plus récent est retenu. Exemple : 05:56 → 06:08 représente 10 minutes dans 05:06–06:06 et 2 minutes dans 06:06–07:06 ; tout l'incrément va au premier créneau. Aucun prorata ni interpolation n'est appliqué. Un long trou de mesures peut donc regrouper la consommation sur une seule barre.
- **Coût de consommation :** les différences du coût cumulé Linky sont conservées et réparties selon cette règle, sans modifier la comptabilité existante. **Équipements :** l'énergie affectée à l'heure est multipliée par son prix historique. **Abonnement :** ajouté séparément au prorata du temps, indépendamment de la règle d'affectation des relevés.
- **Tarif de chaque heure :** le calendrier distributeur configuré fixe la période ; le prix provient de l'historique du capteur BSC correspondant à cette période. Un retard de publication du STGE ne décale ainsi pas les horaires contractuels. Une heure traversant un changement de saison ou de prix reste une lacune : elle n'a pas un tarif unique.
- Les équipements imbriqués ne sont pas comptés deux fois : la part propre d'un parent est séparée de ses enfants. Le solde est nommé **Non attribué**. Si les appareils dépassent le total général, le détail montre l'écart ; aucune mise à l'échelle ne le dissimule.
- Le calcul initial utilise les relevés bruts disponibles. Les heures incomplètes, resets et données indisponibles ne deviennent pas des zéros ; les prix actuels ne remplacent pas des prix historiques manquants. L'affectation temporelle est une convention de répartition, pas une mesure physique supplémentaire à la seconde exacte.

### Conservation des jours et des mois

Depuis 0.4.0, l'intégration conserve une **archive locale des résultats horaires**, indépendamment de l'ouverture du tableau de bord. Cette archive survit aux redémarrages et à la purge des relevés détaillés de Recorder ; elle sert aux trois vues de la carte. Les valeurs par équipement sont conservées avant déduction des sous-compteurs, puis la hiérarchie choisie est appliquée à la consultation.

Au premier démarrage, un rattrapage traite progressivement les journées pour lesquelles l'historique détaillé existe encore, dans les limites du suivi BSC. Le graphique signale ce rattrapage. Un équipement ajouté plus tard peut être reconstitué uniquement sur l'historique encore disponible. Les anciennes périodes sans relevés ni archive restent manquantes : les statistiques horaires à heure pile ne sont pas transformées en mesures à :06.

La collecte en arrière-plan se déclenche toutes les 15 minutes ; une carte ouverte peut demander l'actualisation de la journée courante une fois par minute. Les dernières 48 heures peuvent se compléter à l'arrivée de nouvelles observations. Une lecture tardive après une longue période sans relevés déclenche aussi un rattrapage borné des journées concernées.

Le rattrapage initial est limité à la rétention Recorder et à 366 jours, sans remonter avant le début du suivi BSC. L'archive déjà constituée n'a pas d'expiration automatique. Une installation suit au maximum 60 identités de capteurs ; chaque carte peut sélectionner au maximum 30 équipements. Les sources du tableau Énergie et les sélections manuelles s'ajoutent à cet ensemble, sans effacer les autres.

Les prix et périodes déjà archivés sont conservés. Le calendrier actuellement configuré sert au calcul initial des heures encore absentes de l'archive ; il ne restitue pas un ancien calendrier qui n'a jamais été enregistré. Le total monétaire Linky reste indépendant de ces vues.

Pour vérifier ou modifier les horaires, ouvrir **Configurer/Options** de BSC et avancer jusqu'au calendrier distributeur. Cela ne change pas la source TIC choisie pour le prix courant. Lors d'une mise à jour, les paramètres déjà enregistrés sont conservés.

## 6. Continuité des mesures et limites connues

- **Redémarrage** : index de référence et dépenses sont sauvegardés ensemble, toutes les 60 secondes ainsi qu'à l'arrêt normal. Les kWh depuis la dernière sauvegarde sont récupérés à la prochaine lecture.
- **Coupure de la téléinfo** : les dernières dépenses restent visibles. Le diagnostic et l'attribut `donnees_completes` signalent une lecture incomplète. Les données absentes ne deviennent pas zéro.
- **Arrêt de Home Assistant** : les quatre index permettent de récupérer les quantités par période au retour. Le total récupéré est valorisé au tarif enregistré pour chaque période. Les statistiques de cet intervalle seront affectées au moment de la reprise, sans reconstruction exacte des jours/heures passés.
- **Modification de prix** : les dépenses déjà acquises ne sont pas recalculées. Modifier les prix lorsque les index sont disponibles, au moment du changement. Si une variation de prix survient pendant une absence de mesures, la répartition exacte est inconnue ; l'intervalle non observé utilise le tarif précédent et une note le signale. Pas d'import rétroactif de facture ni de grille future programmée dans cette version.
- **Baisse inattendue d'un index** : le dernier index valide est conservé pour éviter un double comptage après un zéro temporaire. Le diagnostic indique `index_decreased`. Après un remplacement réel du compteur, quatre boutons de reprise sont disponibles mais désactivés par défaut : activer puis utiliser uniquement celui de la période concernée. Cela conserve les coûts acquis et prend la valeur courante comme nouvelle référence.
- **Changement d'entité source** : une nouvelle référence est créée sans facturer tout l'historique du nouveau capteur. L'éventuel intervalle entre les deux sources n'est pas reconstruit.
- **Premier jour/mois** : seuls les montants depuis la mise en service sont suivis. L'abonnement commence à l'installation ; il ne reproduit pas une facture commencée plus tôt.
- **TTC** : les libellés indiquent une estimation. Vérifier accise, TVA, base de CTA, dates d'effet et règles propres au contrat sur une facture complète. Le modèle ne couvre pas avoirs, pénalités, prestations ponctuelles ou régimes fiscaux particuliers non renseignés.
- **Périmètre** : le Linky mesure tout le local. Un coût par brassin strictement séparé du froid, de l'éclairage et des autres équipements demanderait un sous-comptage ou un suivi de session supplémentaire.

## 7. Vérifications incluses

Le dossier `tests` contient des tests exécutables avec Python, sans installer Home Assistant :

```bash
python3 -m unittest discover -s tests -v
```

Ils vérifient les montants de la capture, conversions d'unités, valeurs invalides, bits STGE, quatre index indépendants, reprises après interruption, absence de double comptage, changement de prix, changement de compteur, prorata mensuel et changements d'heure. Des tests de logique de configuration utilisent des doubles minimaux de l'interface Home Assistant.

Le dossier `tests_ha` vérifie également les formulaires avec les véritables composants Home Assistant, la lecture autorisée de l'historique horaire, les préférences Énergie et l'enregistrement automatique du module JavaScript. Ces tests sont exécutés avec Home Assistant 2026.11.0 et 2026.12.0, sous Python 3.14 :

```bash
python -m pip install "homeassistant==2026.12.0"
python -m unittest discover -s tests_ha -v
```

La version 0.2.1 corrige l'erreur « Unknown error occurred » provoquée par un pas de saisie numérique non accepté par Home Assistant lors de l'ouverture des prix.

Le dossier `tests_js` vérifie la carte en JavaScript et fournit un scénario Chromium avec des données de démonstration pour les formats téléphone/ordinateur et les thèmes clair/sombre. Les contrôles sont exécutés dans GitHub Actions ; les captures y sont conservées comme pièces de vérification.

**Ces vérifications ne se connectent pas à un compteur réel ni à votre instance Home Assistant.** La validation finale des entités et de leur correspondance reste à faire sur chaque installation.

## 8. Informations utiles pour terminer le raccordement

Une capture de **Paramètres → Appareils et services → votre intégration téléinfo → Entités**, avec le nom exact de l'intégration, suffit souvent pour déterminer si les quatre index sont présents et identifier le capteur de période. Les informations recherchées sont : EASD01 à EASD04, STGE ou index distributeur actif, unités Wh/kWh et éventuelle puissance active.

La capture doit aussi permettre de distinguer les index fournisseur EASF et les index distributeur EASD. Les codes de compteur/PDL n'ont pas besoin d'être communiqués pour ce raccordement.

## Licence

Code fourni sous [licence MIT](LICENSE). Contributions et signalements bienvenus via les issues et pull requests de ce dépôt. Aucun identifiant de compteur ni secret d'authentification n'est nécessaire dans un rapport de bug ; retirez-les des captures et journaux partagés.
