"""Ambiguity votes, shared by articles and photo albums.

One vote per IP per object (the vote models' unique_together). The parent's
``ambiguity`` count is only ever changed with ``F()`` UPDATEs, here and in
each vote model's ``delete()``, so concurrent voters can't overwrite each
other.
"""

from django.db import transaction
from django.db.models import F
from django.http import JsonResponse
from django.shortcuts import get_object_or_404

from guard.ip import client_ip

VOTE_TYPES = ('increase', 'decrease', 'remove_increase', 'remove_decrease')
_DELTA = {'increase': 1, 'decrease': -1}


def apply_vote(ambiguity_object, vote_model, ip_address, vote_type):
    """Record ``ip_address``'s vote on ``ambiguity_object``.

    ``increase`` / ``decrease`` cast or switch the vote (repeating the same
    one does nothing); ``remove_increase`` / ``remove_decrease`` withdraw it if
    it is that kind. Raises ValueError for any other ``vote_type``.
    """
    if vote_type not in VOTE_TYPES:
        raise ValueError(f'unknown vote type {vote_type!r}')
    with transaction.atomic():
        existing = vote_model.get_by_ambiguity_object(ambiguity_object, ip_address)
        if vote_type.startswith('remove_'):
            if existing and existing.vote_type == vote_type[len('remove_'):]:
                existing.delete()  # the model's delete() undoes its count
            return
        if existing:
            if existing.vote_type == vote_type:
                return
            existing.delete()
        vote_model.create_with_ambiguity_object(
            ip_address=ip_address, ambiguity_object=ambiguity_object, vote_type=vote_type)
        type(ambiguity_object).objects.filter(pk=ambiguity_object.pk).update(
            ambiguity=F('ambiguity') + _DELTA[vote_type])


def vote_view_response(request, parent_model, vote_model):
    """The body of every ambiguity-vote endpoint: POST fields
    ``ambiguity_object_id`` and ``vote_type``; answers JSON."""
    ip_address = client_ip(request)
    if not ip_address:
        return JsonResponse({'status': 'error', 'message': 'Unknown client address'}, status=400)
    try:
        object_id = int(request.POST.get('ambiguity_object_id'))
    except (TypeError, ValueError):
        return JsonResponse({'status': 'error', 'message': 'Invalid object id'}, status=400)
    ambiguity_object = get_object_or_404(parent_model, id=object_id)
    try:
        apply_vote(ambiguity_object, vote_model, ip_address, request.POST.get('vote_type'))
    except ValueError:
        return JsonResponse({'status': 'error', 'message': 'Invalid vote type'}, status=400)
    return JsonResponse({'status': 'success'})
