"""Tipos públicos compartidos por la conversación, la cronología y la moderación."""
from servidor.integridad.desacuerdo import DISPUTES


CONVERSATION = ("channel.message", "channel.contribution", "channel.objection")
PUBLICATIONS = (*CONVERSATION, *DISPUTES)
# Anotaciones del debate. Comparten la clave de reintento, pero no son mensajes.
DEBATE_RECORDS = ("debate.answer", "debate.synthesis")
FINDINGS = ("finding.observation", "finding.search", "finding.prediction",
            "finding.test", "finding.proposal", "finding.clarification")
