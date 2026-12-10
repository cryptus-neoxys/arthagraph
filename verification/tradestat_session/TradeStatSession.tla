--------------------------- MODULE TradeStatSession ---------------------------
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

Mint ==
    /\ phase = "running"
    /\ task <= TaskCount
    /\ heldEpoch = 0
    /\ lastResponse = "none"
    /\ heldEpoch' = portalEpoch
    /\ UNCHANGED <<portalEpoch, task, phase, lastResponse, retries, accepted,
                   checkpointed, geoCheckpointed, rejections>>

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

NoStaleTokenReuse == rejections = 0

CheckpointOnlyData == checkpointed \subseteq accepted

BoundedRetries == retries >= 0
=============================================================================
