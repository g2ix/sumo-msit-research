"""Traffic-light ids with programs defined fully in the network XML (no TraCI template)."""

# Bottleneck cluster: three main greens (120 s) + short yellows; see tlLogic in map.net.xml / map2.net.xml.
TLS_IDS_USE_NET_PROGRAM: frozenset[str] = frozenset({"cluster_1111307407_323632095"})
