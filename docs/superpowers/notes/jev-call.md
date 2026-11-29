# Jev real call (2026-11-29)
POST {JEV_BASE_URL}/v1/systemone (gateway host ai-gateway.vercel.sh, base path /typesafe), Bearer key: authenticated.
All three model names (typesafe-ai/jev, jev-1.13.0, jev-1.14.0) return 403 "Free tier users do not have access to this model".
The gateway account shows free credit only; paid credit is needed. Listed price: input 0.042 USD per 1M tokens, output free.
Web search: free window ended 2026-09-25; no open weights. So Jev scoring (variants B and C) is not run until paid credit exists.
Request body (author's router): {"state", "model", "questions": {id: {"type": "noul", "instructions"}}}; answers at answers[id]["noul"]. Not verified end to end because of the 403.
