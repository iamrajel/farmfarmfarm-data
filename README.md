# farmfarmfarm-data

Catalogue de données et script d'import utilisés par [farmfarmfarm.xyz](https://farmfarmfarm.xyz), un outil de fan pour choisir où farmer de l'or sur World of Warcraft: Forever.

Ce dépôt publie le code qui produit le catalogue et le catalogue lui-même, conformément aux licences des données sources. Le code de l'interface du site n'en fait pas partie.

## Contenu

| Fichier | Rôle |
|---|---|
| `scripts/import-data.py` | Construit le catalogue à partir des sources ci-dessous. |
| `scripts/wowhead_rates.py` | Récupère les échantillons de butin Wowhead Classic (mis en cache, une requête toutes les 2 s). |
| `src/catalog.json` | Catalogue produit : monstres normaux, butin pondéré, dépeçage, monnaie, positions d'apparition, taille des zones, réapparition, points de récolte. |
| `LICENSE` | GNU GPL version 2. |

## Sources

| Source | Données utilisées | Licence |
|---|---|---|
| [VMangos](https://github.com/vmangos/core) | Tables de butin, dépeçage et récolte, monnaie, positions et temps de réapparition, pools de points de récolte (Classic 1.12) | GPL-2.0 |
| [Wowhead Classic](https://www.wowhead.com/classic) | Taux de drop observés (butins comptés / cadavres pillés), utilisés à la place de VMangos dès 200 cadavres et 10 drops ; relevés le 1er décembre 2026 | Données © Wowhead |
| [QuestieDB](https://github.com/Questie/QuestieDB) (Forever) | Monstres, niveaux, positions d'apparition, points de récolte, noms français | Provenance mixte, contributions sous GPL |
| [Everloot](https://everloot.app) | Observations de butin sur Forever (archive du 14 novembre 2026) | CC BY-SA 4.0 |
| [wow-forever-kb](https://github.com/gBlaku/wow-forever-kb) | Objets et prix de vente au marchand, extraits du client | Données du jeu © Blizzard Entertainment |

Version de VMangos utilisée : archive `db-sqlite-70e38cd.zip` de la publication [`db_latest`](https://github.com/vmangos/core/releases/tag/db_latest), téléchargée le 19 novembre 2026 (SHA-256 `7e547ceb11696235cb419d66eb7d8ebb9101117f283d282227bc1101145458c5`). La publication `db_latest` est remplacée à chaque mise à jour de VMangos : une version plus récente produit un catalogue légèrement différent.

Data from Everloot (https://everloot.app), CC BY-SA 4.0. Les observations dérivées incluses dans `src/catalog.json` (champ `o` des monstres) sont diffusées sous la même licence.

## Reconstruire le catalogue

Prérequis : Python 3.11 ou plus récent, sans dépendance externe.

1. Téléchargez l'archive SQLite de VMangos (`db-sqlite-….zip`) depuis la publication `db_latest`, puis extrayez `sqlite-dump/mangos.sqlite` dans `.cache/mangos.sqlite`.
2. Lancez `python scripts/import-data.py`. Les autres sources (QuestieDB, Everloot, wow-forever-kb) sont téléchargées automatiquement dans `.cache/`, puis réutilisées : supprimez un fichier de `.cache/` pour le rafraîchir.
3. Le résultat est écrit dans `src/catalog.json`.

## Limites

- Taux de butin, quantités, monnaie, réapparition et compétences requises viennent de Classic 1.12 : ce sont des hypothèses pour Forever.
- Le contenu ajouté par Forever (nouvelles zones, herbes et minerais) n'est pas encore présent dans les sources.
- Les positions viennent de QuestieDB et peuvent différer légèrement en jeu.

## Licence et mentions

Le script d'import et le catalogue sont distribués sous GNU GPL version 2 (voir `LICENSE`), à l'exception des observations Everloot (CC BY-SA 4.0, voir ci-dessus).

World of Warcraft et ses données sont des marques et contenus de Blizzard Entertainment. farmfarmfarm est un outil de fan indépendant, ni affilié à Blizzard ni approuvé par Blizzard.
