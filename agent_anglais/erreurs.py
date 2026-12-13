"""Exception de l'agent anglais."""


class ErreurAnglais(Exception):
    """Demande refusée ou impossible. Le message est prêt à afficher : jamais de secret, jamais de contenu reçu
    d'un tiers (modèle, mémoire), jamais ce que l'utilisatrice a dit."""
