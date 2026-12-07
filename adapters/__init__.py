"""ArthaGraph ingestion adapters.

Each subpackage owns one upstream government portal and implements
:class:`arthagraph_contracts.AdapterProtocol`. Adapters never write Gold data; they
return typed rows plus published grand totals for reconciliation.
"""
