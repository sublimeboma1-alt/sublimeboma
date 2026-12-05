import json
import socket
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from sub_app.synchronisation.models import SyncState
from sub_app.synchronisation.service import digest, snapshot


class Command(BaseCommand):
    help = 'Envoie les changements locaux vers /misenjour/ (reprise apres coupure).'

    def add_arguments(self, parser):
        parser.add_argument('--watch', action='store_true')
        parser.add_argument('--interval', type=int, default=30)

    def handle(self, *args, **options):
        if settings.SYNC_RECEIVER:
            raise CommandError('Executer ce programme sur le poste local uniquement.')
        if len(settings.SYNC_TOKEN) < 32:
            raise CommandError('Configurer SUBLIME_SYNC_TOKEN avec au moins 32 caracteres.')
        if urlparse(settings.SYNC_URL).scheme != 'https':
            raise CommandError('SUBLIME_SYNC_URL doit utiliser HTTPS.')
        if options['interval'] < 1:
            raise CommandError('Intervalle minimum : 1 seconde.')
        # Verrou de processus, libere automatiquement meme en cas de crash.
        with socket.socket() as lock:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                lock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                lock.bind(('127.0.0.1', 17983))
            except OSError as error:
                raise CommandError('Un programme de synchronisation est deja actif (port 17983).') from error
            while True:
                try:
                    close_old_connections()
                    self.send_once()
                except KeyboardInterrupt:
                    return
                except Exception as error:
                    if not options['watch']:
                        raise CommandError(str(error)) from error
                    self.stderr.write(f'En attente, nouvel essai dans {options["interval"]} s : {error}')
                if not options['watch']:
                    return
                try:
                    time.sleep(options['interval'])
                except KeyboardInterrupt:
                    return

    def send_once(self):
        state, _ = SyncState.objects.get_or_create(source=settings.SYNC_SOURCE)
        if not state.pending:
            current = snapshot()
            missing = sum(len(packet.get('missing_files', [])) for packet in current.values())
            if missing:
                self.stderr.write(f'{missing} fichier(s) absent(s) localement : donnees synchronisees, '
                                  'fichiers existants en ligne conserves. Restaurer le dossier media pour les envoyer.')
            hashes = {identity: digest(packet) for identity, packet in current.items()}
            changes = {identity: packet for identity, packet in current.items()
                       if state.snapshot.get(identity) != hashes[identity]}
            deletes = sorted(set(state.snapshot) - set(current))
            if not changes and not deletes:
                self.stdout.write('Aucune modification en attente.')
                return
            state.pending = {'payload': {'source': settings.SYNC_SOURCE,
                             'revision': state.revision + 1, 'changes': changes, 'deletes': deletes},
                             'snapshot': hashes}
            state.save()
        payload = state.pending['payload']
        request = urllib.request.Request(settings.SYNC_URL, data=json.dumps(payload).encode(),
                  headers={'Authorization': 'Bearer ' + settings.SYNC_TOKEN,
                           'Content-Type': 'application/json'}, method='POST')
        try:
            # Ne jamais transmettre un jeton via une redirection.
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *args, **kwargs):
                    return None
            with urllib.request.build_opener(NoRedirect).open(request, timeout=45) as response:
                ack = json.load(response)
        except urllib.error.HTTPError as error:
            detail = error.read(2000).decode(errors='replace')
            raise CommandError(f'Serveur HTTP {error.code} : {detail}') from error
        if ack.get('revision') != payload['revision'] or ack.get('digest') != digest(payload):
            raise CommandError('Accuse de reception invalide ; lot conserve.')
        state.revision = payload['revision']
        state.snapshot = state.pending['snapshot']
        state.pending = {}
        state.save()
        self.stdout.write(self.style.SUCCESS(f'Lot {state.revision} synchronise.'))
