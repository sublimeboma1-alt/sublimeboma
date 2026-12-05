import hmac
import json
import logging

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import SyncState
from .service import apply, digest


@csrf_exempt
@require_POST
def receive(request):
    if not settings.SYNC_RECEIVER:
        return JsonResponse({'detail': 'Reception desactivee'}, status=404)
    if not settings.SYNC_TOKEN or not hmac.compare_digest(
        request.headers.get('Authorization', ''), 'Bearer ' + settings.SYNC_TOKEN
    ):
        return JsonResponse({'detail': 'Jeton invalide'}, status=403)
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
