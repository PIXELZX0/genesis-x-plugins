# model-gateway

Lets other apps use the models of your Genesis X organization, and its model rules, through an OpenAI-compatible API. Provider keys stay in Genesis X; apps get a Genesis X API key.

Needs a Genesis X release with plugin APIs (later than 1.1.1).

## Set up

1. Install the plugin **for the whole organization** (Plugins › model-gateway › Install). An install on single agents does nothing.
2. Under **For the organization**, press **API** and copy the address.
3. Create a key under **API Keys** with the scope **Plugin APIs**. It can call the APIs plugins add and nothing else.
4. In the app, set the base URL to the address with `/v1` at the end, and the key as its API key.

```python
from openai import OpenAI

client = OpenAI(
    base_url="https://<your Genesis X>/api/orgs/<organization>/plugin-api/model-gateway/v1",
    api_key="gx_live_…",
)
reply = client.chat.completions.create(
    model="rule/everyday",
    messages=[{"role": "user", "content": "Hello"}],
)
```

## Models

| `model` | What answers |
|---|---|
| `<provider>/<model>` | That model of the provider, by the provider's name on the Providers page. It need not be in the provider's model list |
| `rule/<name>` | The model rule: when a model fails or is full, the next one takes over, and a conversation keeps to one model of a split |
| `<model>` | The first provider that lists the model |

`GET /v1/models` lists the rules and the providers' models. The response header `x-gx-model` says which model answered.

## What works

- Streaming, tools, pictures (as `data:` URLs), `reasoning_effort`, `max_tokens` / `max_completion_tokens`, and `stream_options.include_usage`. A model's reasoning comes as `reasoning_content`.
- `temperature`, `top_p` and other sampling settings are ignored.
- `n` above 1, `stop`, a `tool_choice` other than `auto` and `none`, JSON response formats and pictures by web address are refused with an error.
- Chat only: no embeddings, speech or Responses API.

Everyone in the organization can use it with a key of their own. Calls count toward the provider's usage and keep to the limits set on it, but not toward any agent's token budget.
