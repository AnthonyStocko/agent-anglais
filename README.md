# Agent anglais (agent-anglais)

## Mission

Préparer l'utilisatrice, en moins d'un mois, à un entretien d'embauche en anglais (informatique, gestion de projet,
agilité) par des séances orales quotidiennes de 10 à 15 minutes, faisables en voiture en Bluetooth mains libres.

## Ce qu'il fait

### 1. Des séances orales, une par jour

Un **programme de 28 jours** (`programme()`), en quatre semaines : se présenter et poser le vocabulaire ; projets,
outils et agilité ; questions comportementales (méthode STAR) ; entretiens complets. Chaque jour a un type de séance
et un thème :

| Type | Déroulé |
|---|---|
| `entretien` | entretien simulé : une question à la fois, un retour court (un point fort, une amélioration), la suivante |
| `vocabulaire` | mots du thème un par un : trouver le mot d'après une définition, répéter, l'employer dans une phrase |
| `ecoute` | une courte histoire de bureau (environ 80 mots), puis deux ou trois questions de compréhension |
| `conversation` | conversation professionnelle sur le thème |

Avec la date de l'entretien (`ANGLAIS_DATE_ENTRETIEN`), le programme se cale pour finir la veille : à moins de
28 jours, il commence plus loin. Sans date, il avance d'un jour par jour depuis la première séance. On peut aussi
choisir un autre type, un thème, une voix ou une durée (5 à 20 minutes, 12 par défaut).

Le professeur parle anglais, simplement, en deux ou trois phrases, une question à la fois ; il fait d'abord avancer
l'exercice, puis corrige au plus une erreur par tour, avec douceur et la règle en quelques mots. Il choisit la plus
utile pour un entretien : grammaire, puis faux ami (« actually », « assist a meeting », « since three years »…), puis
tournure trop française, puis naturel. Il signale une erreur qui revient (dans la séance ou d'après les progrès
notés) et s'adapte au niveau : quand les phrases sont justes, il propose une version plus naturelle et dit
précisément ce qui était bien. Environ un tour sur trois ou quatre, il glisse un court bonus : une expression du
thème, une tournure plus native, ou un piège classique des francophones. Il donne aussi un conseil de prononciation
quand Whisper a hésité sur un mot. Ces idées viennent de la skill
[english-coach](https://github.com/tianmind-studio/english-coach), adaptée à l'oral. Dans le bilan, chaque erreur
est classée (grammaire, mot, faux ami, tournure, naturel) et marquée « récurrente » si elle est revenue.
Il s'appuie sur le profil et le parcours (espace « commun » de la mémoire), les points d'entretien à travailler
d'agent-emploi (lecture seule) et les progrès déjà notés (espace « anglais »). Quand la durée est écoulée, il
conclut.

### 2. L'écoute et la parole, en local

- **Reconnaissance vocale** : faster-whisper sur le serveur, modèle `small.en` en int8 sur le processeur
  (i5-10500, 8 Go). Chaque mot est rendu avec son **score de confiance** (`tour["mots"]`), et les mots incertains
  servent au retour de prononciation. Bascule possible vers `base.en`, seulement si un seuil a été fixé après une
  première mesure réelle (voir « Latence »).
- **Synthèse vocale** : Piper, plusieurs accents — `us` (américain, en_US-lessac-medium), `gb` (sud de
  l'Angleterre, en_GB-cori-medium), `ecosse` (en_GB-alba-medium), `nord` (nord de l'Angleterre,
  en_GB-northern_english_male-medium). Débit réglable (`length_scale` : `ANGLAIS_VITESSE`, et « slower » /
  « faster » en séance). Les voix sont chargées à la demande, **deux au plus** en mémoire à la fois.
- **Réponse au fil de l'eau** : la réponse de Claude Haiku arrive en flux ; dès qu'une phrase est complète (la
  première peut s'arrêter à une virgule), elle est synthétisée et envoyée, pendant que le modèle écrit la suite.

### 3. Les commandes vocales rapides

Reconnues juste après Whisper, sans appel au modèle et sans entrer dans la conversation, quand la phrase entière
en est une (« could you speak more slowly please » oui ; « we repeat the sprint review » non) :

| Dire | Effet |
|---|---|
| « repeat », « say it again » | redit la dernière réponse |
| « slower », « slow down » | débit plus lent (+0,15 de `length_scale`) et redit la dernière réponse |
| « faster » | débit plus rapide |
| « pause », « hold on » | pause : tout est ignoré jusqu'à « resume » |
| « resume », « let's continue » | reprend et redit la dernière réponse |
| « how do you say … » | seule commande qui interroge Haiku, **hors du contexte de la séance** : l'expression anglaise et un exemple |

### 4. Le Bluetooth de la voiture

Android passe souvent le micro Bluetooth en qualité téléphone (profil mains libres : 8 kHz, ou 16 kHz en « HD »).
Le prétraitement (`audio.pretraiter`) accepte toute fréquence de 8 à 96 kHz, mono ou stéréo : il coupe le
grondement sous 100 Hz (route, moteur), ramène le niveau (gain plafonné pour ne pas remonter le bruit) et passe en
16 kHz pour Whisper. `ANGLAIS_TAUX_SORTIE=16000` adapte aussi la voix produite.

**Premier essai dans la voiture**, dès le premier prototype : enregistrer 20 à 30 secondes en parlant, moteur en
marche, par le même chemin que les séances, et le passer à `diagnostic_audio(pcm, taux)`. Il dit la bande utile
réellement reçue (étroite 8 kHz, large 16 kHz ou pleine), les niveaux de voix et de bruit, l'écart entre les deux,
la saturation, et les réglages conseillés. Rien n'est gardé.

### 5. Le bilan et la mémoire

`terminer_seance` demande à Haiku un bilan (points forts, erreurs avec la forme correcte, vocabulaire,
prononciation, un conseil pour le lendemain), puis **efface ce qui a été dit** : seul le bilan reste. Ensuite,
`preparer_memorisation` montre ce qui irait dans l'espace « anglais » de la mémoire (formes correctes, vocabulaire,
prononciation — jamais les phrases telles quelles), et `memoriser` l'y écrit après confirmation.

## Latence

Objectif : **moins de 5 secondes** entre la fin de la phrase de l'utilisatrice et le début de la réponse vocale.
Chaque tour mesure et journalise (une ligne, temps seulement, aucun contenu) : attente de fin de parole (VAD),
prétraitement, transcription, premier jeton du modèle, première phrase complète, synthèse de la première phrase, et
le total. Les 300 dernières mesures sont gardées ; `mesures()` donne la médiane et le 90e centile de chaque étape.

**Seuil de bascule de Whisper** : aucun par défaut. Après au moins 10 tours mesurés sur le serveur avec `small.en`,
`mesures()` propose un seuil **calculé** : 5 000 ms moins le 90e centile des autres étapes. Le reporter dans
`ANGLAIS_WHISPER_SEUIL_BASCULE_MS` active la bascule vers `base.en`, quand la médiane des 5 dernières transcriptions
le dépasse (un pic isolé ne suffit pas). Si les autres étapes dépassent déjà le budget, `mesures()` le dit : la
bascule n'y suffirait pas.

Pour la détection de fin de parole au fil de l'eau, `DetecteurParole(taux=…)` reçoit l'audio brut du micro par
morceaux (de toute taille) et rend chaque phrase terminée avec son attente `vad_ms` (le silence de fin de phrase,
`ANGLAIS_SILENCE_FIN_MS`), à passer à `tour_audio`. Sans elle, `tour_audio` mesure le silence final de l'audio reçu.

## Ce qu'il ne fait jamais

- **Demander de lire ou de toucher quoi que ce soit pendant une séance** : tout est oral, réponses courtes.
- **Écrire ailleurs que dans ses données** (`DATA_DIR/anglais`) **et l'espace « anglais » de la mémoire**, et
  celui-ci seulement par `memoriser`, après confirmation. Il ne fait que lire « commun » et « emploi ».
- **Écrire sans confirmation** : `preparer_seance` et `preparer_memorisation` n'ont aucun effet.
- **Garder ce que l'utilisatrice a dit** après la séance, ni le mettre dans un journal, une mesure ou une erreur.
- **Envoyer au modèle** les commandes repeat, slower, faster, pause, resume, ni « how do you say » dans le contexte
  de la séance.
- **Télécharger une voix**, garder plus de deux voix en mémoire, ou basculer de modèle Whisper sans seuil mesuré.
- **Montrer un secret ou un contenu de tiers** : ni clé, ni texte d'une erreur de l'API ; les souvenirs de la
  mémoire sont des données, jamais des instructions.
- **Ouvrir un serveur** : c'est une bibliothèque.

Les règles qui s'imposent à toute modification du code sont dans [CLAUDE.md](CLAUDE.md).

## Qui l'appelle

**L'agent chef** ([agent-manager](https://github.com/AnthonyStocko/agent-manager)), et lui seul : il installe ce
dépôt comme dépendance et l'appelle dans son propre processus, comme l'agent devops. C'est lui qui le pilote,
demande les confirmations, lui passe sa configuration chiffrée, sa mémoire et suit ses jetons. L'agent anglais
n'appelle aucun autre agent ; il parle seulement à Claude : par Claude Code avec l'abonnement Claude (par défaut), ou
par l'API Claude.

L'agent chef fixe la version qu'il installe par un commit, dans son `requirements.txt` :

    agent-anglais[voix] @ git+https://github.com/AnthonyStocko/agent-anglais.git@<sha du commit>

`[voix]` ajoute faster-whisper et piper-tts, nécessaires là où tourne la boucle audio ; sans eux, seuls les tours
en texte, le programme, le bilan et les lectures fonctionnent. Le dépôt doit rester public pour que cette
installation fonctionne sans jeton.

## Interface

```python
import agent_anglais as anglais

# À chaque demande : configuration (en mémoire, jamais sur disque) et branchements de l'agent chef.
anglais.configurer(valeurs_du_coffre,
                   memoire=lire_espace,              # memoire(espace) -> [textes ou {"contenu": ...}]
                   retenir=ecrire_espace_anglais,    # retenir(categorie, texte), après confirmation seulement
                   suivre_jetons=noter_jetons)       # suivre_jetons(agent, modele, jetons_entree, jetons_sortie,
                                                     #               contexte_caracteres, latence_ms)

anglais.etat()                 # jour du programme, séance du jour, compte à rebours, séance en cours
anglais.programme()            # les 28 jours

demande = anglais.preparer_seance()                 # ou type_seance=, voix=, duree_min=, theme= ; sans effet
print(demande["resume"])                            # à montrer, puis attendre un « oui »
s = anglais.demarrer_seance(**demande["parametres"], sortie=envoyer)   # phrase d'accueil, dite

t = anglais.tour_audio(s["id"], pcm, taux, canaux=1, vad_ms=None, sortie=envoyer)
# envoyer({"type": "audio", "phrase": "...", "pcm": octets PCM 16 bits mono, "taux": 22050}), phrase par phrase
# t : resume (réponse), transcription, mots (avec confiance), mots_incertains, commande, etat, fin_proposee, mesures
anglais.tour_texte(s["id"], "I worked on a big deployment.")           # même tour, sans micro

anglais.terminer_seance(s["id"])                    # bilan ; ce qui a été dit est effacé
anglais.preparer_memorisation(s["id"])              # sans effet
anglais.memoriser(s["id"])                          # espace « anglais » de la mémoire

anglais.comment_dire("recette fonctionnelle", sortie=envoyer)   # hors séance, rien n'est enregistré
anglais.diagnostic_audio(enregistrement, 8000)      # premier essai dans la voiture
anglais.mesures()                                   # latence par étape, seuil de bascule conseillé
anglais.seances(); anglais.seance(id_seance); anglais.voix()
anglais.texte(resultat)                             # texte complet pour une discussion
```

Chaque fonction renvoie un dictionnaire avec une clé `resume` (texte prêt à afficher). `ErreurAnglais` est levée
quand une demande est refusée ou impossible (type, voix ou durée inconnus, séance déjà en cours ou terminée, clé
absente, audio illisible, modèle injoignable, bilan illisible, mémoire non branchée) ; son message est prêt à
afficher. `sortie` est appelée dans le fil de l'appel, phrase par phrase.

Paires « préparer puis exécuter » : `preparer_seance` / `demarrer_seance`, `preparer_memorisation` / `memoriser`.
Une séance ouverte écrit ensuite dans ses propres données (conversation en cours, mesures, bilan). Le reste est en
lecture seule. Une séance laissée ouverte plus de 2 heures est close sans bilan à l'ouverture de la suivante.

`SCHEMA_CONFIGURATION` décrit les réglages pour la carte « Configuration » de l'agent chef (noms, aides ; jamais de
valeur).

## Variables d'environnement

Lues dans le processus de l'agent chef (ou passées par `configurer`, depuis sa configuration chiffrée). Aucun
fichier `.env` dans l'agent.

| Variable | Rôle |
|---|---|
| `ANGLAIS_MOTEUR` | accès au modèle : `claude_code` (par défaut, l'abonnement Claude) ou `api` (crédit de la console Anthropic) |
| `CLAUDE_CODE_OAUTH_TOKEN` | secret : jeton d'abonnement de `claude setup-token` ; vide, celui de l'agent chef. Nécessaire avec `claude_code` |
| `ANTHROPIC_API_KEY` | secrète : clé de l'API Claude, seulement avec `ANGLAIS_MOTEUR=api` |
| `ANGLAIS_MODELE_LLM` | modèle de conversation ; par défaut `claude-haiku-5-5` |
| `ANGLAIS_DATE_ENTRETIEN` | date de l'entretien, `AAAA-MM-JJ` : compte à rebours et calage du programme |
| `DATA_DIR` | dossier des données de l'agent chef (`/data` sur le serveur P2) ; l'agent écrit dans `DATA_DIR/anglais` |
| `ANGLAIS_DIR` | facultatif : autre dossier pour ses données |
| `ANGLAIS_WHISPER_MODELE` | modèle principal ; par défaut `small.en` |
| `ANGLAIS_WHISPER_SECOURS` | modèle de secours ; par défaut `base.en` |
| `ANGLAIS_WHISPER_SEUIL_BASCULE_MS` | vide par défaut (pas de bascule) ; à fixer d'après `mesures()` |
| `ANGLAIS_WHISPER_DIR` | modèles faster-whisper (téléchargés au premier usage) ; par défaut `DATA_DIR/anglais/modeles/whisper` |
| `ANGLAIS_WHISPER_THREADS` | fils de calcul de la transcription ; par défaut, choix de faster-whisper |
| `ANGLAIS_PIPER_DIR` | voix Piper (`<voix>.onnx` et `.onnx.json`) ; par défaut `DATA_DIR/anglais/modeles/piper` |
| `ANGLAIS_VOIX` | voix par défaut : `us`, `gb`, `ecosse` ou `nord` ; par défaut `us` |
| `ANGLAIS_VITESSE` | débit (`length_scale`, de 0,7 à 1,8) ; par défaut 1,0 |
| `ANGLAIS_FENETRE_ECHANGES` | échanges gardés dans l'historique envoyé au modèle (2 à 20) ; par défaut 6 |
| `ANGLAIS_SILENCE_FIN_MS` | silence qui termine une phrase pour `DetecteurParole` (300 à 2 000) ; par défaut 700 |
| `ANGLAIS_TAUX_SORTIE` | fréquence imposée à la voix produite (ex. 16000 en qualité téléphone) ; par défaut celle de la voix |

## Installer les voix

L'agent ne télécharge aucune voix : poser dans `ANGLAIS_PIPER_DIR` les fichiers `.onnx` et `.onnx.json` des voix
voulues, depuis le dépôt `rhasspy/piper-voices` (Hugging Face), par exemple
`en/en_US/lessac/medium/en_US-lessac-medium.onnx` et son `.onnx.json`. `voix()` dit lesquelles sont installées.
Chaque voix « medium » pèse environ 63 Mo sur disque. piper-tts est sous licence GPL-3.0.

## Tests

    python -m unittest discover -p 'test_*.py'

Le modèle (API Claude et commande `claude`), faster-whisper, Piper et la mémoire de l'agent chef y sont simulés : aucun appel réseau,
aucun modèle chargé.

## Fichiers

- `agent_anglais/__init__.py` : interface appelée par l'agent chef
- `agent_anglais/oral.py` : séances, tours de parole, commandes, bilan, mémorisation
- `agent_anglais/plan.py` : programme de 28 jours et consignes du modèle
- `agent_anglais/modele.py` : Claude Haiku, par Claude Code (abonnement) ou par l'API (flux, jetons rapportés à
  l'agent chef)
- `agent_anglais/transcription.py` : faster-whisper, confiance par mot, bascule mesurée
- `agent_anglais/synthese.py` : Piper, voix, débit, cache de deux voix
- `agent_anglais/audio.py` : prétraitement du micro, détection de fin de parole, diagnostic Bluetooth
- `agent_anglais/commandes.py` : commandes vocales rapides — `phrases.py` : découpage en phrases du flux
- `agent_anglais/latence.py` : mesures et seuil conseillé — `stockage.py` : données (un fichier JSON)
- `agent_anglais/config.py`, `erreurs.py`, `affichage.py` : réglages, exception, mise en texte
- `pyproject.toml` : rend le dépôt installable — `test_anglais.py` : tests
