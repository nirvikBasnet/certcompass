"""Microsoft IQ layers.

  - foundry_iq : grounded retrieval with citations (headline IQ integration).
  - work_iq    : work-context signals informing engagement/scheduling.
  - fabric_iq  : semantic model / ontology + business rules.

All three are wired into the agents; Foundry IQ is the "real" grounding layer that
returns cited answers from the synthetic knowledge base in data/knowledge.
"""
