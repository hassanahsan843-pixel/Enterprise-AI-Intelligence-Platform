# Architecture overview

```mermaid
flowchart TB
  subgraph Presentation
    web[Next.js web app and admin console]
  end
  subgraph API["Identity and API"]
    api[FastAPI: auth, permissions, validation]
  end
  subgraph Application
    app[Conversations, orchestration, business rules]
  end
  subgraph Knowledge
    mq[(RabbitMQ)] --> ing[Ingestion workers]
  end
  subgraph AI
    models[Model server: embeddings, rerank]
    llm[LLM providers]
  end
  subgraph Data
    pg[(PostgreSQL + pgvector)]
    redis[(Redis)]
    s3[(S3 object storage)]
  end
  subgraph Operations
    ops[Evaluation, monitoring, audit, deployment]
  end

  web --> api --> app
  app --> mq
  app --> pg & redis & s3
  ing --> pg & s3 & models
  app --> models & llm
  api -.-> ops
  app -.-> ops
```

Today only the process boundaries and connectivity exist. Behaviour arrives phase by phase.
