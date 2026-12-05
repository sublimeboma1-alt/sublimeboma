import json
import http.cookiejar
from getpass import getpass
import socket
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse, urljoin

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.utils import timezone

from sub_app.synchronisation.models import SyncState, SyncMonitor
from sub_app.synchronisation.service import digest, snapshot
from sub_app.synchronisation.credentials import load_credentials


class Command(BaseCommand):
    help = 'Envoie les changements locaux vers /misenjour/ (reprise apres coupure).'

    def describe_error(self, error):
        message = self.http_error(error) if isinstance(error, urllib.error.HTTPError) else (
            str(error).strip() or type(error).__name__)
        for secret in (getattr(self, 'password', ''), settings.DATABASES['default'].get('PASSWORD', ''), settings.SECRET_KEY):
            if secret:
                message = message.replace(str(secret), '[masque]')
        if not isinstance(error, (CommandError, urllib.error.HTTPError)):
            message = f'{type(error).__name__} : {message}'
        return message[:2000]

    def http_error(self, error):
        try:
            payload = json.loads(error.read(16000).decode('utf-8', errors='replace'))
            detail = payload.get('detail') or payload.get('message') if isinstance(payload, dict) else None
        except (ValueError, OSError):
            detail = None
        if not isinstance(detail, str) or not detail.strip():
            detail = {400: 'Requete invalide.', 401: 'Connexion au site requise.',
                      403: 'Acces refuse : verifier la session administrateur et la protection CSRF.',
                      404: 'Route introuvable ou reception desactivee sur le site.',
                      413: 'Lot trop volumineux pour le serveur.',
                      500: 'Erreur interne du site : consulter le journal PythonAnywhere.',
                      502: 'Application du site indisponible.', 503: 'Site temporairement indisponible.'}.get(
                          error.code, 'Le serveur a refuse la requete.')
        # Ne jamais afficher une page HTML de diagnostic Django.
        return f'Serveur HTTP {error.code} : {detail[:1500]}'

    def report(self, phase, **values):
        SyncMonitor.objects.update_or_create(source=settings.SYNC_SOURCE,
                                             defaults={'phase': phase, **values})

    def add_arguments(self, parser):
        parser.add_argument('--watch', action='store_true')
        parser.add_argument('--interval', type=int, default=30)
        parser.add_argument('--background', action='store_true')

    def handle(self, *args, **options):
        if settings.SYNC_RECEIVER:
            raise CommandError('Executer ce programme sur le poste local uniquement.')
        if urlparse(settings.SYNC_URL).scheme != 'https':
            raise CommandError('SUBLIME_SYNC_URL doit utiliser HTTPS.')
        if options['interval'] < 1:
            raise CommandError('Intervalle minimum : 1 seconde.')
        if not options['background']:
            self.username = input('Compte administrateur du site : ').strip()
            self.password = getpass('Mot de passe du site : ')
        remembered = None
        self.opener = None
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
                    if options['background']:
                        credentials = load_credentials()
                        if not credentials:
                            self.report('setup', last_error='')
                            time.sleep(options['interval'])
                            continue
                        if credentials != remembered:
                            self.username = credentials['username']
                            self.password = credentials['password']
                            self.opener = None
                            remembered = credentials
                    self.report('sending')
                    if self.opener is None:
                        self.connect()
                    self.send_once()
                except KeyboardInterrupt:
                    self.report('stopped')
                    return
                except Exception as error:
                    try:
                        self.report('error', last_error=self.describe_error(error))
                    except Exception:
                        pass  # Une panne de la base locale ne doit pas arreter les reprises.
                    if not options['watch']:
                        raise CommandError(str(error)) from error
                    self.stderr.write(f'En attente, nouvel essai dans {options["interval"]} s : {error}')
                if not options['watch']:
                    self.report('stopped')
                    return
                try:
                    time.sleep(options['interval'])
                except KeyboardInterrupt:
                    self.report('stopped')
                    return

    def connect(self):
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), NoRedirect)
        base = urljoin(settings.SYNC_URL, '/')
        with opener.open(base + 'comptes/api/session/', timeout=45) as response:
            session = json.load(response)
        request = urllib.request.Request(base + 'comptes/api/login/',
            data=json.dumps({'username': self.username, 'password': self.password}).encode(),
            headers={'Content-Type': 'application/json', 'X-CSRFToken': session['csrf_token'],
                     'Referer': base}, method='POST')
        try:
            with opener.open(request, timeout=45) as response:
                session = json.load(response)
        except urllib.error.HTTPError as error:
            raise CommandError('Connexion au site : ' + self.http_error(error)) from error
        if not session.get('user', {}).get('is_superuser'):
            raise CommandError('Ce compte doit etre superadministrateur sur le site.')
        self.csrf = session['csrf_token']
        self.opener = opener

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
                self.report('idle', last_error='')
                self.stdout.write('Aucune modification en attente.')
                return
            state.pending = {'payload': {'source': settings.SYNC_SOURCE,
                             'revision': state.revision + 1, 'changes': changes, 'deletes': deletes},
                             'snapshot': hashes}
            state.save()
        payload = state.pending['payload']
        request = urllib.request.Request(settings.SYNC_URL, data=json.dumps(payload).encode(),
                  headers={'X-CSRFToken': self.csrf, 'Referer': settings.SYNC_URL,
                           'Content-Type': 'application/json'}, method='POST')
        try:
            with self.opener.open(request, timeout=45) as response:
                ack = json.load(response)
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                self.opener = None
            raise CommandError(self.http_error(error)) from error
        if ack.get('revision') != payload['revision'] or ack.get('digest') != digest(payload):
            raise CommandError('Accuse de reception invalide ; lot conserve.')
        state.revision = payload['revision']
        state.snapshot = state.pending['snapshot']
        state.pending = {}
        state.save()
        self.report('idle', last_success=timezone.now(), last_error='',
                    sent_changes=len(payload['changes']), sent_deletes=len(payload['deletes']))
        self.stdout.write(self.style.SUCCESS(f'Lot {state.revision} synchronise.'))
