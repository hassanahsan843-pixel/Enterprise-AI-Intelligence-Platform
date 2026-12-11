# 0001: Modular monolith

**Status:** accepted

**Context:** One developer, several subsystems with shared data and security rules.

**Decision:** One backend codebase and image, with separate processes for the API and for
queue workers. The model server is separate because its dependencies (torch) and scaling
needs differ.

**Consequences:** One place to enforce authorization and tenancy. Modules can be extracted
later if independent scaling or failure isolation justifies it.
