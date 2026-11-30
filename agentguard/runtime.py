import os


def request_timeout():
    return max(5, min(120, float(os.environ.get("AGENTGUARD_REQUEST_TIMEOUT", "25"))))


def thinking_config(model):
    if model.startswith("gemini-3.1-flash-lite"):
        return {"thinking_level": "minimal"}
    return None


def provider_error(error):
    code = getattr(error, "code", None)
    messages = {
        400: "Gemini rejected the request. Check the model and request schema.",
        401: "Gemini authentication failed. Check GEMINI_API_KEY in .env.",
        403: "Gemini denied access. Check the API key and project permissions.",
        404: "The configured Gemini model is unavailable to this account.",
        429: "Gemini quota or rate limit reached. Check your quota before retrying.",
        500: "Gemini encountered a server error. Try again later.",
        503: "Gemini is busy. Try again later or select another model in .env.",
        504: "Gemini's deadline expired. Try again, or select a permission template to skip planning.",
    }
    if isinstance(error, TimeoutError) or "timeout" in type(error).__name__.lower():
        return f"Gemini did not respond within {request_timeout():g}s. Try again or skip planning with a template."
    return messages.get(code, f"Model request failed ({type(error).__name__}).")
