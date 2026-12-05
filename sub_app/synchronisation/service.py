"""Replication unidirectionnelle : le poste local reste la source des donnees."""
import base64
import hashlib
import json
from pathlib import PurePosixPath

from django.apps import apps
from django.core import serializers
from django.core.files.base import ContentFile
from django.db import connection, models, transaction


# Les acces temporaires ne sont pas des donnees scolaires ou comptables.
LOCAL_ONLY_MODELS = {'frais_scolaires.codejeton'}


def models_to_sync():
    return [apps.get_model('auth.User')] + [
        model for model in apps.get_models()
        if model.__module__.startswith('sub_app.')
        and model._meta.app_label != 'synchronisation'
        and model._meta.label_lower not in LOCAL_ONLY_MODELS
    ]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def key(row):
    return f"{row['model']}:{row['pk']}"


def serialize(instance):
    row = json.loads(serializers.serialize('json', [instance]))[0]
    # Les permissions ont des identifiants propres a chaque installation.
    if row['model'] == 'auth.user':
        for field in ('groups', 'user_permissions', 'last_login'):
            row['fields'].pop(field, None)
    return row


def business_differences(model, incoming, existing):
    """Comparer les donnees sans confondre les horodatages automatiques."""
    automatic = {field.name for field in model._meta.fields
                 if getattr(field, 'auto_now', False) or getattr(field, 'auto_now_add', False)}
    left = incoming.get('fields', {})
    right = existing.get('fields', {})
    return sorted(name for name in set(left) | set(right)
                  if name not in automatic and left.get(name) != right.get(name))


def conflict_details(model, incoming, existing):
    names = business_differences(model, incoming, existing)
    details = []
    for name in names[:8]:
        if model._meta.label_lower == 'frais_scolaires.paiement' and name in {
            'montant_paye', 'reference', 'date_paiement', 'frais', 'eleve', 'statut', 'agent', 'mode_paiement'
        }:
            local = str(incoming['fields'].get(name))[:100]
            remote = str(existing['fields'].get(name))[:100]
            details.append(f'{name} (local={local}; en ligne={remote})')
        else:
            details.append(name)
    return ', '.join(details) or 'horodatages automatiques'


def snapshot():
    records = {}
    if connection.vendor == 'mysql' and not connection.in_atomic_block:
        # Un meme instant de lecture pour toutes les tables, meme si un agent
        # enregistre un paiement pendant la preparation du lot.
        with connection.cursor() as cursor:
            cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
    with transaction.atomic():
        for model in models_to_sync():
            for obj in model._base_manager.order_by('pk').iterator():
                row = serialize(obj)
                files = {}
                missing_files = []
                for field in model._meta.fields:
                    if isinstance(field, models.FileField):
                        file = getattr(obj, field.name)
                        if file:
                            try:
                                with file.open('rb') as stream:
                                    files[field.name] = base64.b64encode(stream.read()).decode('ascii')
                            except FileNotFoundError:
                                missing_files.append(field.name)
                records[key(row)] = {'row': row, 'files': files, 'missing_files': missing_files}
    return records


def apply(payload, state, allow_replace=False):
    allowed = {m._meta.label_lower: m for m in models_to_sync()}
    if not isinstance(payload['changes'], dict) or not isinstance(payload['deletes'], list):
        raise ValueError('Format invalide')
    # Accepter les anciens lots deja prepares sans toucher a leurs empreintes :
    # le poste peut encore transmettre des jetons avec son ancienne version.
    changes = {identity: packet for identity, packet in payload['changes'].items()
               if identity.rsplit(':', 1)[0] not in LOCAL_ONLY_MODELS}
    deletes = [identity for identity in payload['deletes']
               if identity.rsplit(':', 1)[0] not in LOCAL_ONLY_MODELS]
    if set(changes).intersection(deletes):
        raise ValueError('Operation dupliquee')
    operations = {}
    preserved_rows = set()
    for identity in list(changes) + deletes:
        label, pk = identity.rsplit(':', 1)
        if label not in allowed:
            raise ValueError('Modele interdit')
        model = allowed[label]
        obj = model._base_manager.filter(pk=pk).first()
        incoming = changes.get(identity, {}).get('row')
        if label == 'auth.user' and obj is not None and incoming is not None:
            # Les comptes restent geres sur chaque installation. Un meme ID
            # doit cependant designer le meme utilisateur pour les liens agents.
            if incoming.get('fields', {}).get('username') != obj.username:
                raise ValueError(f'Compte different pour le meme identifiant : {identity}. '
                                 'Les noms utilisateur local et en ligne doivent correspondre.')
            preserved_rows.add(identity)
        existing = serialize(obj) if obj else None
        actual = digest(existing) if obj else None
        expected = state.snapshot.get(identity)
        if (expected is None and obj is not None and incoming is not None
                and not business_differences(model, incoming, existing)
                and not changes[identity].get('files')):
            # Premiere synchronisation d'une copie existante : conserver la ligne
            # en ligne si seuls les horodatages automatiques different.
            preserved_rows.add(identity)
        if expected is not None and actual != expected and identity not in preserved_rows:
            raise ValueError(f'Conflit en ligne : {identity}')
        if expected is None and obj is not None:
            if not allow_replace and identity not in preserved_rows and digest(incoming) != actual:
                details = conflict_details(model, incoming, existing) if incoming else 'suppression sans historique'
                raise ValueError(f'Identifiant deja utilise en ligne : {identity}. '
                                 f'Champs differents : {details}')
        if identity in deletes and expected is None:
            raise ValueError('Suppression non suivie')
        operations[identity] = (model, pk)

    # Toutes les lignes sont appliquees avant le controle des relations.
    with connection.constraint_checks_disabled():
        for identity in deletes:
            model, pk = operations[identity]
            # Pas de cascade implicite : chaque suppression doit venir du poste.
            with connection.cursor() as cursor:
                cursor.execute(
                    f'DELETE FROM {connection.ops.quote_name(model._meta.db_table)} '
                    f'WHERE {connection.ops.quote_name(model._meta.pk.column)} = %s', [pk])
            state.snapshot.pop(identity, None)
        objects = []
        for identity, packet in changes.items():
            row = packet['row']
            if key(row) != identity:
                raise ValueError('Identifiant incoherent')
            if identity in preserved_rows:
                continue
            model, _ = operations[identity]
            # Copie : ne pas modifier le contenu signe par le hash du lot.
            row = json.loads(json.dumps(row))
            for field_name in packet.get('missing_files', []):
                field = model._meta.get_field(field_name)
                if not isinstance(field, models.FileField):
                    raise ValueError('Champ fichier invalide')
                existing = model._base_manager.filter(pk=row['pk']).first()
                if existing and getattr(existing, field_name):
                    row['fields'][field_name] = getattr(existing, field_name).name
            for field_name, encoded in packet.get('files', {}).items():
                field = model._meta.get_field(field_name)
                if not isinstance(field, models.FileField):
                    raise ValueError('Champ fichier invalide')
                content = base64.b64decode(encoded, validate=True)
                name = PurePosixPath(row['fields'][field_name]).name
                target = f'sync/{hashlib.sha256(content).hexdigest()}/{name}'
                if not field.storage.exists(target):
                    target = field.storage.save(target, ContentFile(content))
                row['fields'][field_name] = target
            for deserialized in serializers.deserialize('json', json.dumps([row])):
                deserialized.save(save_m2m=False)
                objects.append(deserialized)
        for obj in objects:
            if obj.m2m_data:
                for name, values in obj.m2m_data.items():
                    getattr(obj.object, name).set(values)
        connection.check_constraints()
    for identity in changes:
        model, pk = operations[identity]
        state.snapshot[identity] = digest(serialize(model._base_manager.get(pk=pk)))
