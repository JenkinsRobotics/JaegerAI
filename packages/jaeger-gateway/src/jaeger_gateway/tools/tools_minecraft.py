"""Native tools registered exclusively by the installed Market workflow."""


def register_minecraft_tools(runtime, reg):
    reg(
        "minecraft_status",
        "Observe Jaeger's headless Mineflayer Minecraft body state, coordinates, active goal, and learned Voyager skills.",
        {"type": "object", "properties": {}},
        lambda _args: {
            "embodiment": runtime.minecraft.observe(),
            "learned_skills": [
                s.to_dict() for s in runtime.minecraft_skills.list_skills()[:10]
            ],
        },
        read_only=True,
        source="jaeger-embodiment-minecraft",
    )
    reg(
        "minecraft_act",
        "Control Jaeger's headless Minecraft embodiment including Mindcraft & ARES co-op actions "
        "(connect, disconnect, set_goal, move_to, gather, chat, read_chat, nearby_players, "
        "follow_player, go_to_player, give_to_player, eat, go_to_bed, guard_area, build_blueprint, "
        "save_location, list_locations, goto_location, join_guide, lan_broadcast, set_mode, stop_actions, step, checkpoint, pause).",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "connect",
                        "disconnect",
                        "set_goal",
                        "move_to",
                        "gather",
                        "chat",
                        "read_chat",
                        "nearby_players",
                        "follow_player",
                        "go_to_player",
                        "give_to_player",
                        "eat",
                        "go_to_bed",
                        "guard_area",
                        "build_blueprint",
                        "save_location",
                        "list_locations",
                        "goto_location",
                        "join_guide",
                        "lan_broadcast",
                        "set_mode",
                        "stop_actions",
                        "step",
                        "checkpoint",
                        "pause",
                    ],
                },
                "goal": {"type": "string"},
                "host": {"type": "string"},
                "port": {"type": "integer"},
                "bedrock_port": {"type": "integer"},
                "username": {"type": "string"},
                "player": {"type": "string"},
                "name": {"type": "string"},
                "notes": {"type": "string"},
                "blueprint": {
                    "type": "string",
                    "enum": ["shelter", "monument", "farm", "town_hall"],
                },
                "radius": {"type": "integer"},
                "distance": {"type": "integer"},
                "mode": {
                    "type": "string",
                    "enum": [
                        "self_preservation",
                        "auto_eat",
                        "self_defense",
                        "unstuck",
                        "follow_player",
                        "guard_area",
                    ],
                },
                "enabled": {"type": "boolean"},
                "message": {"type": "string"},
                "code": {"type": "string"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "z": {"type": "integer"},
                "item": {"type": "string"},
                "count": {"type": "integer"},
                "since_id": {"type": "integer"},
                "reason": {"type": "string"},
            },
            "required": ["action"],
        },
        lambda args: (
            runtime.minecraft.checkpoint(reason=str(args.get("reason") or "agent"))
            if args["action"] == "checkpoint"
            else (
                runtime.minecraft.pause(reason=str(args.get("reason") or "agent"))
                if args["action"] == "pause"
                else runtime.minecraft.act(str(args["action"]), args)
            )
        ),
        read_only=False,
        source="jaeger-embodiment-minecraft",
    )
