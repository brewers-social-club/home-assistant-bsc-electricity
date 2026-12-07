# Changelog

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
