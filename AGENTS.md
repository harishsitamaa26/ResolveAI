# ResolveAI Project Guidance

## Project requirements

ResolveAI is a Week 3 Agentic AI assignment for an e-commerce business. It provides intelligent customer support and autonomous resolution of customer complaints.

The application must demonstrate:

- Autonomous decision-making within clear, documented boundaries
- Dynamic tool calling
- Multi-step execution
- Persistent state management
- Conditional control flow
- Error recovery with bounded retries
- Human approval for sensitive actions
- End-to-end complaint resolution

Use fictional customer and order data. Refunds must be simulated and must never process real payments. Require human approval for sensitive actions. Never hardcode API keys or other secrets.

## Technology stack

- Python
- LangChain and LangGraph
- ReAct agent pattern
- Mistral AI as the primary LLM, accessed through OpenRouter
- Langfuse for observability
- SQLite for application data and persistent memory
- Streamlit for the frontend
- Pydantic for validation
- Pytest for tests
- Git and GitHub for version control

## Development standards

- Keep the architecture modular, with clear separation between UI, agent orchestration, tools, data access, configuration, and schemas.
- Work incrementally, following the phases in `docs/project_plan.md`.
- Test each component before moving to the next phase.
- Validate inputs and structured data with Pydantic where appropriate.
- Keep tool behavior explicit and bounded. Add retry limits and meaningful error handling.
- Persist conversation or workflow state in SQLite where required.
- Make approval gates visible in the workflow and record approval decisions.
- Use environment configuration for credentials and settings. Keep `.env` out of version control.
- Keep customer examples fictional and avoid real personal or payment data.
- Document behavior, setup, and known limitations as the project develops.

## Scope boundary

At this stage, create and maintain project documentation only. Do not install dependencies or implement the application until instructed.
