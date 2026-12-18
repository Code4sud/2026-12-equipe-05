# S1 dans Gazebo · 17 décembre 2026

> Copie versionnée d'un rapport généré dans `logs/banc/` (non versionné). Les liens vers les photos, les journaux et les JSON ne marchent que sur le poste qui a lancé les essais.

**3 seeds sur 3 réussies après reprise, 2 sur 3 au premier passage.** Quatre
exécutions du banc complet avec les règles locales. Durée moyenne des trois
missions réussies de 185,2 s hors chargement, 209,0 s chargement compris.
La tentative interrompue (30,7 s), le reset et les essais de saisie seule
sont exclus des moyennes.

| Seed | Durée hors chargement | Écart pince-cube à l'approche | Distance finale au centre du plateau |
|---|---:|---:|---:|
| [1](2026-12-17_204021_131114_S1_seed1/04_fin_top_rgb.png) | 186,4 s | 7,14 px / 7,45 mm | 16,5 mm |
| [2 après reprise](2026-12-17_204908_834459_S1_seed2/04_fin_top_rgb.png) | 182,5 s | 8,16 px / 8,47 mm | 4,3 mm |
| [3](2026-12-17_204550_146353_S1_seed3/04_fin_top_rgb.png) | 186,8 s | 7,47 px / 7,76 mm | 18,4 mm |

Les trois vues finales montrent le cube bleu sur le plateau bleu, à z = 7 mm.
Les écarts à l'approche incluent l'avance volontaire des doigts inclinés.
Leur centre est estimé depuis le repère du boîtier et les angles publiés.

**Diagnostic.** Les premiers survols donnaient 31 à 53 mm d'écart. Après
recalibration jusqu'à x = 40,4 cm et correction de l'axe des mâchoires
(−22 mm à 30°), deux mesures sur trois étaient exploitables, à 4,1 et
10,5 mm. La troisième lecture d'état a échoué. Le bout des doigts à
+35 mm restait au-dessus du petit cube (+5 mm). À −10 mm, la seed 1
[glissait encore](2026-12-17_202609_538439_S1_seed1/02_fermeture_gripper_rgb.png).
Une avance de 7,1 mm calculée d'après l'inclinaison a permis de la saisir.

**Incident résolu.** Sur la [seed 2](2026-12-17_204400_425878_S1_seed2/01_fin_top_rgb.png),
des erreurs HTTP 500 répétées sur l'état du bras ont interrompu l'ouverture.
Le banc a réinitialisé la sandbox et rechargé la scène. La seed a été
relancée séparément après la série. La reprise automatique ajoutée depuis a
été testée hors ligne. Aucun dépôt en échec ne reste à reprendre.

**Branche test/10+15 · 368 tests réussis.** Commits 121bbdb (calibration),
18bafa8 (mâchoires), ca35712 (hauteur), 0d9686f (inclinaison),
804d749 (banc et survol) et 6ebf68a (reprise).

**Suite.** Contrôler la saisie des grands cubes et la destination à droite
sur S2, puis le tri sur S3, S4 et S7. Des objets dépassent la portée sur
les images archivées de S3 et S7. Valider les prises spatiales S5 et S6
dans Gazebo, fournir les règles et contrôler le résultat global de S8,
puis tester le dialogue S9 jusqu'à la reprise après clarification.
