"""Studio declarations for first-party tool packs, including existing installed copies."""


def register(ctx):
    def add(tool, title, action, fields, multiline=(), description=""):
        if tool in ctx.tool_entries and tool not in ctx.studios:
            ctx.register_studio(
                tool,
                title=title,
                action=action,
                fields=fields,
                multiline=multiline,
                description=description,
            )

    if ctx.plugin_id == "avatar-production":
        add(
            "render_presenter",
            "Avatar Production Studio",
            "Render draft",
            dict(
                title="Video title",
                script="Narration",
                avatar="Presenter",
                voice="Voice",
                reference="Motion reference",
                scenes="Directed scenes",
                demo="Use the robot rehearsal",
            ),
            ("script",),
            "Write a script or supply directed scenes. Preview a narrated 720p draft with gestures, expressions, lip sync and captions.",
        )
        add(
            "composite_avatar",
            "Avatar overlay",
            "Composite draft",
            dict(
                screen="Background clip",
                avatar="Green screen clip",
                narration="Voice recording",
                draft="Use a draft background",
            ),
        )
    elif ctx.plugin_id == "youtube-director":
        source = dict(source="Reference video", start_s="Start in seconds")
        add("study_video", "YouTube Director", "Study 12 seconds", source)
        add(
            "remix_plan",
            "Shot planner",
            "Plan shots",
            dict(**source, topic="Original topic"),
        )
        add(
            "cut_draft",
            "Rough cut",
            "Cut draft",
            dict(**source, topic="Original topic", footage="Footage filenames"),
        )
        add(
            "finish_video",
            "Narrated cut",
            "Finish video",
            dict(
                episode_id="Episode ID",
                draft="Draft filename",
                narration="Narration filename",
            ),
        )
    elif ctx.plugin_id == "generative-studio":
        add(
            "generate_image",
            "Generative Studio",
            "Generate image",
            dict(prompt="Image prompt", format="Format", seed="Seed"),
            ("prompt",),
        )
    elif ctx.plugin_id == "camera-production":
        add(
            "camera_export",
            "Camera export",
            "Export clip",
            dict(source="Source clip", hardware="Use hardware encoding"),
        )
