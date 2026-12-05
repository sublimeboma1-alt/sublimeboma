"""Lancer : python synchroniser.py (ou --une-fois pour un seul envoi)."""
import argparse
import os


def main():
    parser = argparse.ArgumentParser(description='Envoyer les changements locaux vers Sublime en ligne.')
    parser.add_argument('--une-fois', action='store_true', help='Effectuer un seul envoi puis quitter.')
    parser.add_argument('--automatique', action='store_true', help='Utiliser la connexion enregistree dans le suivi.')
    args = parser.parse_args()

    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'sublime.settings')
    import django
    django.setup()
    from django.conf import settings
    from django.core.management import call_command
    from django.core.management.base import CommandError

    if settings.SYNC_RECEIVER:
        parser.exit(1, 'Lancez ce programme sur le poste local, pas sur le serveur.\n')
    print(f'Base locale -> {settings.SYNC_URL}', flush=True)
    if not args.une_fois:
        print('Envoi des changements toutes les 30 secondes. Ctrl+C pour arreter.', flush=True)
    try:
        call_command('sync_online', watch=not args.une_fois, interval=30, background=args.automatique)
    except CommandError as error:
        parser.exit(1, f'{error}\n')
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
