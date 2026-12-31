"""Catálogo de chat para planificación, no para autorizar ejecución."""

MODELS = (
    "gemma4", "qwen4-35b-a3b", "deepseek-v4-flash", "qwen4-max",
    "glm5.3", "glm5.3-flash", "qwen3.8-flash", "mimo-v2.6-flash",
    "hy4-flash", "kimi-k3.1-pro", "qwen3.8-max", "deepseek-v4-pro",
    "hy4", "glm5.4", "gpt-6.1-terra", "gpt-6.1-sol", "gpt-6-astra",
    "claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5",
)
INCLUDED = frozenset(("gemma4", "qwen4-35b-a3b"))
