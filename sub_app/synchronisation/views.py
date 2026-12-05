import json
import logging

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_GET
from django.utils import timezone

from .models import SyncState, SyncMonitor
from .service import apply, digest


def receiver_mode(request):
    # Le domaine sert uniquement a presenter le suivi du site en mode reception.
    # La fonction HTTP de reception ne depend d'aucun chemin d'installation.
    return settings.SYNC_RECEIVER or request.get_host().split(':', 1)[0] == 'sublimeboma.pythonanywhere.com'


@csrf_protect
@require_POST
def configure(request):
    if receiver_mode(request) or not request.user.is_authenticated or not request.user.is_superuser:
        return JsonResponse({'detail': 'Configuration reservee a l’administrateur local'}, status=403)
    try:
        # Le stockage Windows n'est necessaire que sur le poste emetteur.
        from .credentials import save_credentials
        payload = json.loads(request.body)
        username = payload['username'].strip()
        password = payload['password']
        if not username or not isinstance(password, str) or not password:
            raise ValueError('Saisissez le compte administrateur du site et son mot de passe.')
        save_credentials(username, password)
    except (ValueError, KeyError, TypeError, AttributeError):
        return JsonResponse({'detail': 'Compte et mot de passe requis.'}, status=400)
    except Exception:
        logging.getLogger(__name__).exception('Echec de configuration de la connexion automatique')
        return JsonResponse({'detail': 'Impossible d’enregistrer la connexion sur ce poste.'}, status=500)
    return JsonResponse({'detail': 'Connexion enregistree. Le programme va verifier le compte et reprendre automatiquement.'})


@require_GET
def status(request):
    if not request.user.is_authenticated or not request.user.is_active or not request.user.is_superuser:
        return JsonResponse({'detail': 'Connexion administrateur requise'}, status=403)
    state = SyncState.objects.filter(source=settings.SYNC_SOURCE).first()
    monitor = SyncMonitor.objects.filter(source=settings.SYNC_SOURCE).first()
    pending = (state.pending or {}).get('payload', {}) if state else {}
    alive = bool(monitor and (timezone.now() - monitor.heartbeat).total_seconds() < 120)
    receiver = receiver_mode(request)
    configured = True
    if not receiver:
        from .credentials import credential_path
        configured = credential_path().exists()
    phase = ('received' if state and state.revision else 'waiting') if receiver else (
        monitor.phase if alive else 'stopped')
    response = JsonResponse({
        'mode': 'receiver' if receiver else 'sender', 'phase': phase,
        'configured': configured,
        'revision': state.revision if state else 0,
        'last_success': state.updated_at if receiver and state and state.revision else (
            monitor.last_success if monitor else None),
        'heartbeat': monitor.heartbeat if monitor and not receiver else None,
        'last_error': monitor.last_error if monitor and not receiver else '',
        'pending_changes': len(pending.get('changes', {})),
        'pending_deletes': len(pending.get('deletes', [])),
        'sent_changes': monitor.sent_changes if monitor else 0,
        'sent_deletes': monitor.sent_deletes if monitor else 0,
    })
    response['Cache-Control'] = 'no-store'
    return response


@csrf_protect
@require_POST
def receive(request):
    if not request.user.is_authenticated or not request.user.is_active or not request.user.is_superuser:
        return JsonResponse({'detail': 'Connexion administrateur requise'}, status=403)
    try:
        payload = json.loads(request.body)
        if payload['source'] != settings.SYNC_SOURCE:
            raise ValueError('Source non autorisee')
        checksum = digest(payload)
        with transaction.atomic():
            SyncState.objects.get_or_create(source=payload['source'])
            state = SyncState.objects.select_for_update().get(source=payload['source'])
            if payload['revision'] == state.revision and checksum == state.digest:
                return JsonResponse({'revision': state.revision, 'digest': checksum})
            if payload['revision'] != state.revision + 1:
                raise ValueError('Revision incoherente : verifier les etats de synchronisation')
            apply(payload, state, settings.SYNC_ALLOW_INITIAL_REPLACE and state.revision == 0)
            state.revision = payload['revision']
            state.digest = checksum
            state.save()
        return JsonResponse({'revision': state.revision, 'digest': checksum})
    except (ValueError, KeyError, TypeError) as error:
        return JsonResponse({'detail': str(error)}, status=409)
    except Exception:
        logging.getLogger(__name__).exception('Echec de reception du lot')
        return JsonResponse({'detail': 'Lot annule : verifier les journaux du serveur'}, status=409)
