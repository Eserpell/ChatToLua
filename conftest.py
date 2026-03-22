def pytest_addoption(parser):
    parser.addoption("--model", default=None,
                     help="Override LLM model for extraction tests (e.g. llama3.1:8b)")
