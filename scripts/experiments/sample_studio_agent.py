"""Trusted local example. Uses only a seat's visible observations and legal choices."""


class Agent:
    def decide(self, view, options):
        option = next((o for o in options if o["action_type"] == "talk"), options[0])
        response = {}
        if option["action_type"] == "talk":
            response = {"speech": "我还想听听其他人的判断，尤其是大家准备投谁。"}
        return {"option_id": option["option_id"], "response": response}
