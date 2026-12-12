"""unimem — UniMem Protocol client."""

__version__ = "1.0.0"
PROTOCOL_VERSION = "1.0.0"


def wrap_openai(client, **options):
    from unimem.completion_wrappers import wrap_openai as wrapper

    return wrapper(client, **options)


def wrap_anthropic(client, **options):
    from unimem.completion_wrappers import wrap_anthropic as wrapper

    return wrapper(client, **options)


def wrap_litellm(completion=None, **options):
    from unimem.completion_wrappers import wrap_litellm as wrapper

    return wrapper(completion, **options)


def _mcp_resource_callable(fn):
    """Wrap Cython-compiled resource callables in a plain Python function for Pydantic."""
    import inspect

    if inspect.isfunction(fn):
        return fn
    params = list(inspect.signature(fn).parameters)
    if not params:

        def _resource_zero() -> str:
            return fn()

        wrapper = _resource_zero
    elif params == ["identity"]:

        def _resource_identity(identity: str) -> str:
            return fn(identity)

        wrapper = _resource_identity
    else:
        return fn
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper
