"""Pass this file as entry_source to extension_scaffold for a local script timer."""


def register(ctx):
    def estimate(args):
        words = len(str(args.get("script") or "").split())
        pace = args.get("pace", 150)
        if not words or type(pace) is not int or not 60 <= pace <= 300:
            return {
                "ok": False,
                "hint": "Enter narration and a pace of 60–300 words per minute.",
            }
        return {"ok": True, "words": words, "seconds": round(words * 60 / pace, 1)}

    ctx.register_tool(
        "reading_time",
        estimate,
        read_only=True,
        description="Estimate spoken duration before rendering a draft.",
        parameters={
            "type": "object",
            "required": ["script"],
            "properties": {
                "script": {"type": "string", "maxLength": 6000},
                "pace": {"type": "integer", "minimum": 60, "maximum": 300},
            },
        },
    )
    ctx.register_studio(
        "reading_time",
        title="Script timer",
        action="Estimate duration",
        fields={"script": "Narration", "pace": "Words per minute (default 150)"},
        multiline=["script"],
    )
