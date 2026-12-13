"""Order help articles by their relevance to an incoming search query."""


def rank(request: dict) -> list[str]:
    """Return the article IDs in display order, most relevant first.

    Args:
        request (dict): A query and a mapping of article IDs to relevance scores.
            Higher scores indicate stronger matches.

    Returns:
        list[str]: All article IDs in ranked order.
    """
    scores = request["scores"]
    return sorted(scores, key=scores.get)
