// Adapted from Hermes Agent v1.0.3 settings-home and settings-home-copy (MIT).
export const groups = [
  {
    "title": "Your account and data",
    "description": "Who is signed in, your plan, what you have used, and your past chats.",
    "rows": [
      {
        "id": "billing",
        "label": "Account & Plan",
        "icon": "users",
        "description": "Your Jaeger account, plan and billing"
      },
      {
        "id": "usage",
        "label": "Usage",
        "icon": "coins",
        "description": "How much AI you have used, by model and by agent"
      },
      {
        "id": "sessions",
        "label": "Chats & History",
        "icon": "archive",
        "description": "Archiving old chats, and where new chats start"
      },
      {
        "id": "backup",
        "label": "Backup & Transfer",
        "icon": "upload",
        "description": "Back up your settings, or move them to another computer"
      }
    ]
  },
  {
    "title": "Models",
    "description": "Choose the main model, backup fallbacks, subagents, and provider keys.",
    "rows": [
      {
        "id": "models",
        "label": "Models & fallbacks",
        "icon": "cpu",
        "description": "Main model, fallback chain, subagent delegation, and auxiliary models"
      },
      {
        "id": "providers",
        "label": "Providers & Keys",
        "icon": "zap",
        "description": "Manage the accounts and API keys the active agent uses to access AI models."
      },
      {
        "id": "control-plane",
        "label": "Control Plane",
        "icon": "chart-line",
        "description": "Capability tiers and routing, provider health and cooldowns, budgets and spend, and active background jobs"
      }
    ]
  },
  {
    "title": "Look and feel",
    "description": "How Jaeger looks, and how it gets your attention.",
    "rows": [
      {
        "id": "appearance",
        "label": "Appearance",
        "icon": "colors-swatch",
        "description": "Light or dark, text size, language and background"
      },
      {
        "id": "notifications",
        "label": "Notifications",
        "icon": "bell",
        "description": "Alerts when Jaeger needs you, and its sounds"
      },
      {
        "id": "keybinds",
        "label": "Keyboard Shortcuts",
        "icon": "keyboard",
        "description": "Keys for common actions, and how to change them"
      }
    ]
  },
  {
    "title": "Your computers",
    "description": "Where your agents run, and whether Jaeger is running well there.",
    "rows": [
      {
        "id": "gateway",
        "label": "Machines",
        "icon": "server",
        "description": "Computers your agents run on, and connecting more of them"
      },
      {
        "id": "system",
        "label": "System",
        "icon": "chart-line",
        "description": "Check that Jaeger is running well on this computer, and fix problems"
      }
    ]
  },
  {
    "title": "Help and advanced",
    "description": "Updates, guides, and options for power users. Most people never need Advanced.",
    "rows": [
      {
        "id": "about",
        "label": "About & Updates",
        "icon": "circle-info",
        "description": "Your version, and getting the latest one"
      },
      {
        "id": "documentation",
        "label": "Documentation",
        "icon": "book-open",
        "description": "Guides and answers on the Jaeger website"
      },
      {
        "id": "plugins",
        "label": "Plugins",
        "icon": "plug",
        "description": "Settings pages added by your installed plugins"
      },
      {
        "id": "advanced",
        "label": "Advanced",
        "icon": "settings-cog",
        "description": "Startup, limits, import and export, and other technical options"
      }
    ]
  }
];
