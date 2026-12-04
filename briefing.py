"""Deterministic scoring and draft copy from bounded, attributed evidence."""
import re
from urllib.parse import urlsplit

RULES = {
    'github_release': (45, 'a release', 'a release-to-onboarding checklist'),
    'hiring_spike': (30, 'engineering hiring', 'a developer onboarding checklist'),
    'funding_round': (20, 'an expansion', 'a developer adoption checklist'),
}
POSITIONING = re.compile(r'\b(?:developer portal|developer tools|api tooling|sdk)\b', re.I)


def https_host(url):
    if not isinstance(url, str) or len(url) > 2048:
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme == 'https' and parsed.username is None and parsed.port in (None, 443):
            return parsed.hostname
    except ValueError:
        pass
    return None


def validate_attribution(domain: str, research: dict) -> None:
    if https_host(research.get('url')) != domain or research.get('domain') != domain:
        raise ValueError('research evidence does not match the account domain')


def build_brief(domain: str, signal_type: str, research: dict) -> tuple[dict, str]:
    validate_attribution(domain, research)
    url = research['url']
    signal_points, topic, offer = RULES[signal_type]
    links = research.get('social_links')
    github = isinstance(links, list) and any(
        https_host(link) == 'github.com' for link in links[:20]
    )
    description = research.get('description')
    match = POSITIONING.search(description[:1000]) if isinstance(description, str) else None
    factors = [
        {'criterion': 'Signal relevance', 'points': signal_points, 'basis': signal_type},
        {'criterion': 'Homepage links to GitHub', 'points': 35 if github else 0, 'basis': url},
        {'criterion': 'Developer tooling mentioned', 'points': 20 if match else 0,
         'basis': match.group().lower() if match else 'No matching phrase in description'},
    ]
    score = {'rubric': 'developer-tools-v1', 'total': sum(f['points'] for f in factors),
             'maximum': 100, 'factors': factors}
    if match and github:
        opener = "I saw your homepage mentions developer tooling and links to GitHub. "
        question = "Can a new developer get from your docs to a working example without asking the team for help?"
        audience = 'Developer experience or engineering lead'
    else:
        opener = ""
        question = "Is developer onboarding on your team's roadmap this quarter?"
        audience = 'Engineering lead, pending fit confirmation'
        offer = 'a short set of questions to assess developer onboarding'
    # Only template-controlled text enters messages. The raw evidence stays in
    # the review packet, where the reviewer can check each claim.
    draft = (
        f"Account: {domain}\n"
        f"Audience: {audience}\n"
        f"Why now: The intake records {topic}. Verify the event before using it in outreach.\n"
        f"Offer: Share {offer}.\n\n"
        f"Touch 1 | Subject: A checklist for your developer team\n"
        f"Hi, {opener}If {topic} is changing how your team brings developers onboard, "
        f"would it help if I sent {offer}?\n\n"
        "Touch 2 | Subject: Re: A checklist for your developer team\n"
        f"{question} Happy to share a few ideas if that is relevant.\n\n"
        "Touch 3 | Subject: Closing the loop\n"
        "I’ll close the loop here. If developer onboarding becomes a priority, "
        f"reply and I’ll send {offer}."
    )
    return score, draft
