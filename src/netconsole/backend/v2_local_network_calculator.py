"""The existing pure address calculators, without network tasks or legacy state."""

from fastapi import Body, FastAPI, HTTPException, Response
from netconsole.services.network_tools.toolbox.ip_calc import (
    TableResult, ipv4_calculate, ipv6_calculate, plan_vlsm, split_subnets,
    summarize_routes, wildcard_calculate,
)

_MAX_TEXT = 16384
_MAX_LINES = 500


def _text(value):
    if type(value) is not str or len(value)>_MAX_TEXT or len(value.splitlines())>_MAX_LINES:
        raise ValueError("地址计算输入超过上限")
    return value


def _integer(value,minimum,maximum):
    if type(value) is not int or not minimum<=value<=maximum:
        raise ValueError("地址计算分页或前缀参数无效")
    return value


def _exact_json(value):
    # JavaScript numbers cannot represent IPv6 address totals. Keep
    # exact decimal wire values when larger than MAX_SAFE_INTEGER.
    if type(value) is int and abs(value)>9007199254740991:
        return str(value)
    if isinstance(value,dict):
        return {key:_exact_json(item) for key,item in value.items()}
    if isinstance(value,list):
        return [_exact_json(item) for item in value]
    return value


def install_local_network_calculator(app: FastAPI) -> None:
    @app.post("/api/v2/integer/local-calculator/{operation}")
    def calculate(operation: str,response: Response,payload: object=Body(...)):
        response.headers["Cache-Control"]="no-store"
        expected={
            "ipv4":{"text"},"ipv6":{"text"},"vlsm":{"parent","requests"},
            "subnets":{"parent","target_prefix","page","page_size"},
            "summarize":{"text"},"wildcard":{"text"},
        }
        if operation not in expected:
            raise HTTPException(404,"本地地址计算不包含网络探测")
        if type(payload) is not dict or set(payload)!=expected[operation]:
            raise HTTPException(422,"地址计算参数不完整")
        try:
            if operation=="ipv4": result=ipv4_calculate(_text(payload["text"]))
            elif operation=="ipv6": result=ipv6_calculate(_text(payload["text"]))
            elif operation=="vlsm": result=plan_vlsm(_text(payload["parent"]),_text(payload["requests"]))
            elif operation=="subnets":
                result=split_subnets(_text(payload["parent"]),_integer(payload["target_prefix"],1,32),
                    page=_integer(payload["page"],1,2**32),page_size=_integer(payload["page_size"],1,500))
            elif operation=="summarize": result=summarize_routes(_text(payload["text"]))
            else: result=wildcard_calculate(_text(payload["text"]))
        except (ValueError,OverflowError):
            raise HTTPException(422,"地址计算输入无效") from None
        data={"rows":result.rows,"summary":result.summary,"errors":result.errors} if isinstance(result,TableResult) else {"rows":[],"summary":result,"errors":[]}
        return _exact_json(data)
