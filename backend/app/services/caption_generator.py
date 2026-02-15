from openai import OpenAI

from app.config import settings


def generate_social_caption(
    clip_title: str, clip_description: str, platform: str = "instagram"
) -> str:
    """Generate a social media caption with hashtags using OpenAI."""
    client = OpenAI(api_key=settings.openai_api_key)

    platform_guidance = {
        "instagram": "Include 20-30 relevant hashtags. Use line breaks between caption and hashtags.",
        "youtube": "Include 3-5 relevant hashtags at the end. Keep it concise for YouTube Shorts.",
        "tiktok": "Include 5-10 trending hashtags. Use a casual, engaging tone.",
    }

    guidance = platform_guidance.get(platform, platform_guidance["instagram"])

    response = client.chat.completions.create(
        model=settings.openai_model,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a social media expert. Generate an engaging caption "
                    f"for a short-form video clip. {guidance}"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Video title: {clip_title}\n"
                    f"Description: {clip_description}\n\n"
                    f"Generate a {platform} caption:"
                ),
            },
        ],
    )

    return response.choices[0].message.content.strip()
