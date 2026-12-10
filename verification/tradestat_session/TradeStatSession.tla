--------------------------- MODULE TradeStatSession ---------------------------
\* The TradeStat fetch session: a rotating Laravel CSRF token, a bounded
\* retry loop, and a checkpoint that must only accept real data pages.
\*
\* Code under test:
\*   adapters/tradestat_meidb/fetch.py
\*     _fetch_csrf_token, _remember_csrf_token, _download_task, fetch
\*
\* Replay constants:
\*   ReuseStaleToken = TRUE  reproduces f65c37b (cached token replayed after
\*                           the portal rotated the session).
\*   TrustAny200     = TRUE  reproduces 726a662 (a body-level geo-block page
\*                           checkpointed as data).
EXTENDS Integers, FiniteSets, TLC

CONSTANTS TaskCount, MaxRetries, ReuseStaleToken, TrustAny200

VARIABLES heldEpoch, portalEpoch, task, phase, lastResponse, retries,
          accepted, checkpointed, geoCheckpointed, rejections

vars == <<heldEpoch, portalEpoch, task, phase, lastResponse, retries,
          accepted, checkpointed, geoCheckpointed, rejections>>

Init ==
    /\ heldEpoch = 0
    /\ portalEpoch = 1
    /\ task = 1
    /\ phase = "running"
    /\ lastResponse = "none"
    /\ retries = MaxRetries
    /\ accepted = {}
    /\ checkpointed = {}
    /\ geoCheckpointed = {}
    /\ rejections = 0

\* GET the form and mint the currently valid token.
Mint ==
    /\ phase = "running"
    /\ task <= TaskCount
    /\ heldEpoch = 0
    /\ lastResponse = "none"
    /\ heldEpoch' = portalEpoch
    /\ UNCHANGED <<portalEpoch, task, phase, lastResponse, retries, accepted,
                   checkpointed, geoCheckpointed, rejections>>

\* POST with the held token. The portal rotates the session after every POST.
\* The response may embed the new token (WithToken) or not (WithoutToken).
PostDataWithToken ==
    /\ phase = "running"
    /\ task <= TaskCount
    /\ lastResponse = "none"
    /\ heldEpoch = portalEpoch
    /\ portalEpoch' = portalEpoch + 1
    /\ lastResponse' = "data"
    /\ heldEpoch' = IF ReuseStaleToken THEN heldEpoch ELSE portalEpoch'
    /\ UNCHANGED <<task, phase, retries, accepted, checkpointed,
                   geoCheckpointed, rejections>>

PostDataWithoutToken ==
    /\ phase = "running"
    /\ task <= TaskCount
    /\ lastResponse = "none"
    /\ heldEpoch = portalEpoch
    /\ portalEpoch' = portalEpoch + 1
    /\ lastResponse' = "data"
    /\ heldEpoch' = IF ReuseStaleToken THEN heldEpoch ELSE 0
    /\ UNCHANGED <<task, phase, retries, accepted, checkpointed,
                   geoCheckpointed, rejections>>

\* A 200 page with a geo-block body and no data stamp. The fixed adapter
\* raises; the past adapter carried it into the checkpoint.
PostGeoBlock ==
    /\ phase = "running"
    /\ task <= TaskCount
    /\ lastResponse = "none"
    /\ heldEpoch = portalEpoch
    /\ portalEpoch' = portalEpoch + 1
    /\ lastResponse' = "geo"
    /\ heldEpoch' = IF ReuseStaleToken THEN heldEpoch ELSE 0
    /\ UNCHANGED <<task, phase, retries, accepted, checkpointed,
                   geoCheckpointed, rejections>>

\* A POST with a token the portal already rotated away. The portal rejects it,
\* the adapter must clear the cache and retry with a fresh GET.
PostStale ==
    /\ phase = "running"
    /\ task <= TaskCount
    /\ lastResponse = "none"
    /\ heldEpoch # portalEpoch
    /\ heldEpoch # 0
    /\ lastResponse' = "rejected"
    /\ rejections' = rejections + 1
    /\ UNCHANGED <<heldEpoch, portalEpoch, task, phase, retries, accepted,
                   checkpointed, geoCheckpointed>>

Retry ==
    /\ phase = "running"
    /\ lastResponse = "rejected"
    /\ retries > 0
    /\ heldEpoch' = 0
    /\ lastResponse' = "none"
    /\ retries' = retries - 1
    /\ UNCHANGED <<portalEpoch, task, phase, accepted, checkpointed,
                   geoCheckpointed, rejections>>

Fail ==
    /\ phase = "running"
    /\ lastResponse = "rejected"
    /\ retries = 0
    /\ phase' = "failed"
    /\ UNCHANGED <<heldEpoch, portalEpoch, task, lastResponse, retries,
                   accepted, checkpointed, geoCheckpointed, rejections>>

Checkpoint ==
    /\ phase = "running"
    /\ task <= TaskCount
    /\ lastResponse = "data"
    /\ accepted' = accepted \cup {task}
    /\ checkpointed' = checkpointed \cup {task}
    /\ task' = task + 1
    /\ retries' = MaxRetries
    /\ lastResponse' = "none"
    /\ UNCHANGED <<heldEpoch, portalEpoch, phase, geoCheckpointed, rejections>>

CheckpointGeo ==
    /\ phase = "running"
    /\ TrustAny200
    /\ task <= TaskCount
    /\ lastResponse = "geo"
    /\ checkpointed' = checkpointed \cup {task}
    /\ geoCheckpointed' = geoCheckpointed \cup {task}
    /\ task' = task + 1
    /\ retries' = MaxRetries
    /\ lastResponse' = "none"
    /\ UNCHANGED <<heldEpoch, portalEpoch, phase, accepted, rejections>>

RejectGeo ==
    /\ phase = "running"
    /\ task <= TaskCount
    /\ lastResponse = "geo"
    /\ phase' = "failed"
    /\ UNCHANGED <<heldEpoch, portalEpoch, task, lastResponse, retries,
                   accepted, checkpointed, geoCheckpointed, rejections>>

Done ==
    /\ phase = "running"
    /\ task > TaskCount
    /\ UNCHANGED <<heldEpoch, portalEpoch, task, phase, lastResponse, retries,
                   accepted, checkpointed, geoCheckpointed, rejections>>

Next ==
    \/ Mint
    \/ PostDataWithToken
    \/ PostDataWithoutToken
    \/ PostGeoBlock
    \/ PostStale
    \/ Retry
    \/ Fail
    \/ Checkpoint
    \/ CheckpointGeo
    \/ RejectGeo
    \/ Done

Spec == Init /\ [][Next]_vars

\* A cached token is never replayed after the portal rotated it.
NoStaleTokenReuse == rejections = 0

\* A checkpointed task always came from a real data page.
CheckpointOnlyData == checkpointed \subseteq accepted

\* The retry loop cannot run past its bound.
BoundedRetries == retries >= 0
=============================================================================
