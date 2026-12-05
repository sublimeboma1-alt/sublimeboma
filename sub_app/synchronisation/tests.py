import json
from unittest.mock import patch
from io import BytesIO

from django.test import TransactionTestCase, override_settings
from django.contrib.auth import get_user_model
import urllib.request

from sub_app.noyau.models import IdentiteEtablissement
from .models import SyncState, SyncMonitor
from .service import digest, serialize


@override_settings(SYNC_RECEIVER=True, SYNC_SOURCE='test')
class ReceiveTests(TransactionTestCase):
    def test_initial_copy_ignores_automatic_timestamps_without_overwriting(self):
        obj = IdentiteEtablissement.objects.create(pk=900, nom='Ecole')
        original_date = obj.date_creation
        payload = self.payload()
        payload['changes']['noyau.identiteetablissement:900']['row'] = serialize(obj)
        payload['changes']['noyau.identiteetablissement:900']['row']['fields']['date_creation'] = '2020-01-01T00:00:00Z'
        self.assertEqual(self.send(payload).status_code, 200)
        obj.refresh_from_db()
        self.assertEqual(obj.date_creation, original_date)

    def test_payment_conflict_reports_business_values_and_keeps_payment_date(self):
        from .service import business_differences, conflict_details
        from sub_app.frais_scolaires.models import Paiement
        local = {'fields': {'montant_paye': '200.00', 'date_paiement': '2026-12-05', 'date_modification': 'old'}}
        remote = {'fields': {'montant_paye': '100.00', 'date_paiement': '2026-12-04', 'date_modification': 'new'}}
        self.assertEqual(business_differences(Paiement, local, remote), ['date_paiement', 'montant_paye'])
        message = conflict_details(Paiement, local, remote)
        self.assertIn('local=200.00; en ligne=100.00', message)
        self.assertIn('date_paiement', message)

    def test_legacy_pending_batch_preserves_finance_tokens(self):
        from sub_app.frais_scolaires.models import CodeJeton
        token = CodeJeton.objects.create(pk=3, code='ONLINE-TOKEN', est_actif=False)
        packet = {'row': serialize(token), 'files': {}}
        packet['row']['fields'].update(code='LOCAL-TOKEN', est_actif=True)
        payload = self.payload()
        payload['changes']['frais_scolaires.codejeton:3'] = packet
        new_packet = json.loads(json.dumps(packet))
        new_packet['row']['pk'] = 4
        payload['changes']['frais_scolaires.codejeton:4'] = new_packet
        checksum = digest(payload)
        response = self.send(payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['digest'], checksum)
        token.refresh_from_db()
        self.assertEqual(token.code, 'ONLINE-TOKEN')
        self.assertFalse(token.est_actif)
        self.assertFalse(CodeJeton.objects.filter(pk=4).exists())
        self.assertTrue(IdentiteEtablissement.objects.filter(pk=900).exists())
        self.assertEqual(self.send({'source': 'test', 'revision': 2, 'changes': {},
                                   'deletes': ['frais_scolaires.codejeton:3']}).status_code, 200)
        self.assertTrue(CodeJeton.objects.filter(pk=3).exists())

    def test_snapshot_excludes_finance_access_tokens(self):
        from .service import snapshot
        from sub_app.frais_scolaires.models import CodeJeton
        CodeJeton.objects.create(pk=3, code='LOCAL-ONLY-TOKEN')
        self.assertNotIn('frais_scolaires.codejeton:3', snapshot())

    def test_existing_account_keeps_online_password_and_permissions(self):
        identity = f'auth.user:{self.admin.pk}'
        original = self.admin.password
        row = serialize(self.admin)
        row['fields'].update(password='different-local-hash', is_superuser=False, is_staff=False)
        payload = self.payload()
        payload['changes'][identity] = {'row': row, 'files': {}}
        self.assertEqual(self.send(payload).status_code, 200)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.password, original)
        self.assertTrue(self.admin.is_superuser)
        self.assertTrue(self.admin.is_staff)
        self.assertTrue(IdentiteEtablissement.objects.filter(pk=900).exists())

    def test_account_id_collision_with_different_username_blocks_batch(self):
        row = serialize(self.admin)
        row['fields']['username'] = 'autre-personne'
        payload = self.payload()
        payload['changes'][f'auth.user:{self.admin.pk}'] = {'row': row, 'files': {}}
        response = self.send(payload)
        self.assertEqual(response.status_code, 409)
        self.assertIn('noms utilisateur', response.json()['detail'])
        self.assertFalse(IdentiteEtablissement.objects.filter(pk=900).exists())

    @override_settings(SYNC_RECEIVER=False)
    def test_hosted_receiver_does_not_require_windows_credentials_module(self):
        import sys
        with patch.dict(sys.modules, {'sub_app.synchronisation.credentials': None}):
            self.assertEqual(self.send(self.payload()).status_code, 200)
            response = self.client.get('/misenjour/statut/', HTTP_HOST='sublimeboma.pythonanywhere.com')
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()['configured'])

    @override_settings(SYNC_RECEIVER=False)
    def test_url_triggers_receive_without_configuration_flag(self):
        self.assertEqual(self.send(self.payload()).status_code, 200)
        self.assertEqual(IdentiteEtablissement.objects.get(pk=900).nom, 'Ecole')
        self.assertEqual(self.client.get('/misenjour/').status_code, 405)

    @override_settings(SYNC_RECEIVER=False)
    def test_hosted_status_uses_receiver_mode(self):
        response = self.client.get('/misenjour/statut/', HTTP_HOST='sublimeboma.pythonanywhere.com')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['mode'], 'receiver')

    def test_error_details_and_password_redaction(self):
        from .management.commands.sync_online import Command
        from django.core.management.base import CommandError
        from urllib.error import HTTPError
        command = Command()
        command.password = 'private-online-password'
        failure = HTTPError('https://example.com/misenjour/', 409, 'Conflict', {},
                            BytesIO(b'{"detail":"Identifiant deja utilise en ligne : eleves.eleve:42"}'))
        message = command.describe_error(failure)
        self.assertIn('HTTP 409', message)
        self.assertIn('eleves.eleve:42', message)
        self.assertNotIn(command.password, command.describe_error(CommandError('Erreur ' + command.password)))
        html = HTTPError('https://example.com/misenjour/', 403, 'Forbidden', {},
                         BytesIO(b'<html>private debug information</html>'))
        self.assertNotIn('private debug information', command.describe_error(html))
        self.assertIn('CSRF', command.describe_error(HTTPError(
            'https://example.com/misenjour/', 403, 'Forbidden', {}, BytesIO(b''))))

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('sync-admin', password='test-password')
        self.client.force_login(self.admin)

    def payload(self, name='Ecole', revision=1):
        row = serialize(IdentiteEtablissement(id=900, nom=name))
        # auto_now fields must have concrete values in a fixture.
        row['fields']['date_creation'] = '2026-01-01T00:00:00Z'
        row['fields']['date_modification'] = '2026-01-01T00:00:00Z'
        return {'source': 'test', 'revision': revision,
                'changes': {'noyau.identiteetablissement:900': {'row': row, 'files': {}}}, 'deletes': []}

    def send(self, payload):
        return self.client.post('/misenjour/', json.dumps(payload), content_type='application/json')

    def test_authentication(self):
        self.client.logout()
        self.assertEqual(self.send(self.payload()).status_code, 403)
        self.assertFalse(SyncState.objects.exists())

    def test_non_admin_is_rejected(self):
        user = get_user_model().objects.create_user('normal', password='test-password')
        self.client.force_login(user)
        self.assertEqual(self.send(self.payload()).status_code, 403)

    def test_csrf_is_required(self):
        from django.test import Client
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post('/misenjour/', json.dumps(self.payload()),
                                    content_type='application/json').status_code, 403)

    @override_settings(SYNC_RECEIVER=False)
    def test_monitor_reports_pending_and_detects_stale_process(self):
        import datetime
        from django.utils import timezone
        SyncState.objects.create(source='test', pending={'payload': {
            'changes': {'private-data': {'secret': 'never exposed'}}, 'deletes': ['old-row']}})
        monitor = SyncMonitor.objects.create(source='test', phase='sending')
        response = self.client.get('/misenjour/statut/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['phase'], 'sending')
        self.assertEqual(response.json()['pending_changes'], 1)
        self.assertEqual(response.json()['pending_deletes'], 1)
        self.assertNotContains(response, 'never exposed')
        SyncMonitor.objects.filter(pk=monitor.pk).update(heartbeat=timezone.now() - datetime.timedelta(minutes=3))
        self.assertEqual(self.client.get('/misenjour/statut/').json()['phase'], 'stopped')

    def test_monitor_requires_admin(self):
        self.client.logout()
        self.assertEqual(self.client.get('/misenjour/statut/').status_code, 403)

    @override_settings(SYNC_RECEIVER=False)
    def test_windows_credentials_encrypted_and_configure_requires_admin(self):
        import tempfile
        from pathlib import Path
        from .credentials import load_credentials
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'credentials.bin'
            with self.settings(SYNC_CREDENTIAL_FILE=path):
                response = self.client.post('/misenjour/connexion/', json.dumps({
                    'username': 'admin-en-ligne', 'password': 'a-private-password-123'}), content_type='application/json')
                self.assertEqual(response.status_code, 200)
                self.assertNotIn(b'a-private-password-123', path.read_bytes())
                self.assertEqual(load_credentials()['password'], 'a-private-password-123')
                self.assertTrue(self.client.get('/misenjour/statut/').json()['configured'])
                self.client.logout()
                self.assertEqual(self.client.post('/misenjour/connexion/', '{}', content_type='application/json').status_code, 403)

    def test_create_retry_update_delete(self):
        first = self.payload()
        self.assertEqual(self.send(first).status_code, 200)
        self.assertEqual(self.send(first).status_code, 200)
        self.assertEqual(IdentiteEtablissement.objects.get(pk=900).nom, 'Ecole')
        self.assertEqual(self.send(self.payload('Modifie', 2)).status_code, 200)
        self.assertEqual(IdentiteEtablissement.objects.get(pk=900).nom, 'Modifie')
        deletion = {'source': 'test', 'revision': 3, 'changes': {},
                    'deletes': ['noyau.identiteetablissement:900']}
        self.assertEqual(self.send(deletion).status_code, 200)
        self.assertFalse(IdentiteEtablissement.objects.filter(pk=900).exists())

    def test_conflict_and_atomic_rollback(self):
        self.assertEqual(self.send(self.payload()).status_code, 200)
        IdentiteEtablissement.objects.filter(pk=900).update(nom='Modification en ligne')
        self.assertEqual(self.send(self.payload('Local', 2)).status_code, 409)
        self.assertEqual(IdentiteEtablissement.objects.get(pk=900).nom, 'Modification en ligne')
        self.assertEqual(SyncState.objects.get().revision, 1)

    def test_invalid_batch_rolls_back_first_row(self):
        payload = self.payload()
        payload['changes']['noyau.identiteetablissement:901'] = {'row': {
            'model': 'noyau.identiteetablissement', 'pk': 901, 'fields': {'inconnu': True}}}
        with self.assertLogs('sub_app.synchronisation.views', level='ERROR'):
            self.assertEqual(self.send(payload).status_code, 409)
        self.assertFalse(IdentiteEtablissement.objects.filter(pk=900).exists())

    def test_initial_collision_is_blocked(self):
        IdentiteEtablissement.objects.create(pk=900, nom='Autre ecole')
        self.assertEqual(self.send(self.payload()).status_code, 409)

    def test_first_sync_existing_copy_plus_new_local_records(self):
        common = IdentiteEtablissement.objects.create(pk=900, nom='Donnee commune')
        remote_only = IdentiteEtablissement.objects.create(pk=902, nom='Donnee seulement en ligne')
        payload = self.payload()
        identity = 'noyau.identiteetablissement:900'
        payload['changes'][identity]['row'] = serialize(common)
        new_row = json.loads(json.dumps(payload['changes'][identity]))
        new_row['row']['pk'] = 901
        new_row['row']['fields']['nom'] = 'Nouvelle donnee locale'
        payload['changes']['noyau.identiteetablissement:901'] = new_row
        self.assertEqual(self.send(payload).status_code, 200)
        self.assertEqual(IdentiteEtablissement.objects.filter(pk=900).count(), 1)
        self.assertEqual(IdentiteEtablissement.objects.get(pk=901).nom, 'Nouvelle donnee locale')
        remote_only.refresh_from_db()
        self.assertEqual(remote_only.nom, 'Donnee seulement en ligne')
        self.assertEqual(self.send(payload).status_code, 200)
        self.assertEqual(IdentiteEtablissement.objects.filter(pk__in=[900, 901, 902]).count(), 3)

    def test_first_sync_conflict_does_not_partially_import_new_records(self):
        IdentiteEtablissement.objects.create(pk=900, nom='Version differente en ligne')
        payload = self.payload()
        new_row = json.loads(json.dumps(payload['changes']['noyau.identiteetablissement:900']))
        new_row['row']['pk'] = 901
        payload['changes']['noyau.identiteetablissement:901'] = new_row
        self.assertEqual(self.send(payload).status_code, 409)
        self.assertFalse(IdentiteEtablissement.objects.filter(pk=901).exists())
        self.assertEqual(IdentiteEtablissement.objects.get(pk=900).nom, 'Version differente en ligne')

    @override_settings(SYNC_RECEIVER=False, SYNC_URL='https://example.com/misenjour/')
    def test_offline_batch_is_retried_before_new_changes(self):
        from .management.commands.sync_online import Command
        command = Command()
        command.opener = urllib.request.build_opener()
        command.csrf = 'test'
        IdentiteEtablissement.objects.create(nom='Avant la coupure')
        with patch('urllib.request.OpenerDirector.open', side_effect=OSError('Hors connexion')):
            with self.assertRaises(OSError):
                command.send_once()
        state = SyncState.objects.get(source='test')
        payload = state.pending['payload']
        self.assertTrue(payload)
        later = IdentiteEtablissement.objects.create(nom='Cree apres la coupure')
        ack = BytesIO(json.dumps({'revision': payload['revision'], 'digest': digest(payload)}).encode())
        with patch('urllib.request.OpenerDirector.open', return_value=ack):
            command.send_once()
        state.refresh_from_db()
        self.assertFalse(state.pending)
        self.assertEqual(state.revision, 1)
        # The newly created row will appear in the next diff.
        self.assertNotIn(f'noyau.identiteetablissement:{later.pk}', state.snapshot)

    def test_wrong_revision(self):
        self.assertEqual(self.send(self.payload(revision=2)).status_code, 409)
        self.assertFalse(IdentiteEtablissement.objects.filter(pk=900).exists())

    def test_snapshot_detects_bulk_updates(self):
        from .service import snapshot
        obj = IdentiteEtablissement.objects.create(nom='Avant')
        before = snapshot()
        IdentiteEtablissement.objects.filter(pk=obj.pk).update(nom='Apres')
        after = snapshot()
        identity = f'noyau.identiteetablissement:{obj.pk}'
        self.assertNotEqual(digest(before[identity]), digest(after[identity]))
