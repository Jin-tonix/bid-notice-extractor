# Jev real call (2026-11-29)
POST {JEV_BASE_URL}/v1/systemone (base host ai-gateway.vercel.sh, path /typesafe) with Bearer key: reaches the gateway.
Response 403: "Free tier users do not have access to this model. Add AI Gateway credits ...".
So the account behind the key has no AI Gateway credits; Jev scoring cannot run until credits are added.
/typesafe/v1/systemone and /systemone return 404 (wrong paths for this base).
Request body (from the author's router): {"state", "model": "typesafe-ai/jev", "questions": {id: {"type": "noul", "instructions": ...}}}; answers at answers[id]["noul"]. Not verified end to end because of the 403.
