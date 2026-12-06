"""Append user confirmations to existing project chats without altering the schema."""

import json
from dataclasses import asdict
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from metanoia_ai.domain.project_context import (
    CONTEXT_VERSION,
    ConfirmedFact,
    ContextTopic,
)
from metanoia_ai.infrastructure.db.chat_repository import NotOwnedError
from metanoia_ai.infrastructure.db.project_chat_repository import ADD_MESSAGE

FACTS = text("""
    SELECT DISTINCT ON (m."ProposalJson"->>'topic')
           m."ProposalJson"->>'topic' AS topic, m."ProposalJson"->>'statement' AS statement
    FROM "ChatMessage" m
    JOIN "ChatConversation" cv ON cv."Id" = m."ConversationId"
    JOIN "Project" p ON p."Id" = cv."ProjectId"
    WHERE p."UserId" = :user_id AND p."Id" = :project_id AND cv."Scope" = 'Project'
      AND m."ProposalJson"->>'version' = :version
      AND m."Sender" IN ('AI', 'User')
    ORDER BY m."ProposalJson"->>'topic', m."CreatedAt" DESC, m."Id" DESC
""")


class SqlProjectContextStore:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def facts(self, user_id: UUID, project_id: UUID) -> tuple[ConfirmedFact, ...]:
        rows = await self.session.execute(
            FACTS,
            {"user_id": user_id, "project_id": project_id, "version": CONTEXT_VERSION},
        )
        return tuple(
            ConfirmedFact(ContextTopic(row.topic), row.statement) for row in rows
        )

    async def record(
        self, user_id: UUID, conversation_id: UUID, fact: ConfirmedFact
    ) -> None:
        # PostgreSQL reserves ProposalJson for AI rows. This metadata row is
        # excluded from chat history by its version. The fact still comes from the user.
        row = await self.session.execute(
            ADD_MESSAGE,
            {
                "user_id": user_id,
                "conversation_id": conversation_id,
                "sender": "AI",
                "content": fact.statement,
                "proposal": json.dumps({"version": CONTEXT_VERSION, **asdict(fact)}),
            },
        )
        if row.one_or_none() is None:
            raise NotOwnedError(str(conversation_id))
