# model-gateway

Lets other apps use the models of your Genesis X organization, and its model rules, through an OpenAI-compatible API. Provider keys stay in Genesis X; apps get a Genesis X API key.

Version 1.1 needs a Genesis X release later than 1.2.1.

## Set up

1. An owner or admin installs the plugin (Plugins › model-gateway › Install). It is for the whole organization.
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

The Responses API and embeddings work with the same client:

```python
client.responses.create(model="rule/everyday", input="Hello")
client.embeddings.create(model="<provider>/<embedding model>", input=["Hello"])
```

## Models

| `model` | What answers |
|---|---|
| `<provider>/<model>` | That model of the provider, by the provider's name on the Providers page. It need not be in the provider's model list |
| `rule/<name>` | The model rule: when a model fails or is full, the next one takes over, and a conversation keeps to one model of a split |
| `<model>` | The first provider that lists the model |

Rules are for chat models only. `GET /v1/models` lists the rules, the providers' chat models and the organization's embedding model. The response header `x-gx-model` says which model answered.

## What works

- `/v1/chat/completions`, `/v1/responses`, `/v1/embeddings`, `/v1/models` and `/v1/models/<model>`.
- Streaming, tools, `tool_choice`, `parallel_tool_calls`, `stop`, `reasoning_effort`, token limits and `stream_options.include_usage`. A model's reasoning comes as `reasoning_content`, or as a reasoning item in the Responses API.
- JSON answers (`json_object`, `json_schema`). A model that takes no such setting is asked for the format in words, so check the answer of those.
- `temperature`, `top_p`, `frequency_penalty`, `presence_penalty` and `seed`, where the provider has them. When a model refuses one, it is asked again without them.
- Pictures, as `data:` URLs or by public web address (PNG, JPEG, GIF or WebP, 20 MB each).

## What does not

- `n` above 1, sound and files.
- The Responses API stores nothing: send the whole conversation in `input`. `previous_response_id`, `background` and OpenAI's own tools are refused. With `include: ["reasoning.encrypted_content"]` reasoning can be sent back.
- Embeddings of token lists, and `dimensions` other than the model's own. Their token counts are estimates.
- Speech, images and files endpoints.

Everyone in the organization can use it with a key of their own. Calls count toward the provider's usage and keep to the limits set on it, but not toward any agent's token budget.
