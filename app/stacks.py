import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class StackProfile:
    name: str
    display_name: str
    guidance: str
    codeql_language: str
    commands: dict[str, list[list[str]]]
    detection: list[dict]

    def checks(self, workspace: str) -> list[list[str]]:
        root = Path(workspace)
        if self.name == "generic":
            if (root / "Makefile").is_file():
                makefile = (root / "Makefile").read_text(encoding="utf-8")
                if "test:" in makefile:
                    return [["make", "test"]]
            if (root / "go.mod").is_file():
                return [["go", "test", "./..."]]
            if (root / "Cargo.toml").is_file():
                return [["cargo", "test", "--locked"]]
            if list(root.glob("*.sln")) or list(root.glob("*.csproj")):
                return [["dotnet", "test"]]
            raise ValueError("No safe test command for this repository. Add a stack profile before publishing")
        if self.name in {"angular", "node"}:
            package = root / "package.json"
            if not package.is_file():
                raise ValueError("A package.json is required for this stack")
            scripts = json.loads(package.read_text(encoding="utf-8")).get("scripts") or {}
            commands = [["npm", "ci"] if (root / "package-lock.json").is_file() else ["npm", "install", "--ignore-scripts"]]
            if "test:ci" in scripts:
                commands.append(["npm", "run", "test:ci"])
            elif "test" in scripts and "no test specified" not in scripts["test"].lower():
                commands.append(["npm", "run", "test", "--", "--watch=false"] if self.name == "angular" else ["npm", "run", "test"])
            else:
                raise ValueError("No runnable test script (test or test:ci) in package.json")
            build = "build:prod" if "build:prod" in scripts else "build" if "build" in scripts else None
            if build:
                commands.append(["npm", "run", build])
            elif self.name == "angular":
                raise ValueError("Angular project has no build script")
            return commands
        tool = next((marker for marker in self.commands if marker != "default" and (root / marker).is_file()), "default")
        if tool not in self.commands:
            raise ValueError(f"No supported build file found for stack {self.name}")
        return self.commands[tool]


class StackRegistry:
    def __init__(self, directory=None):
        directory = Path(directory) if directory else Path(__file__).resolve().parent.parent / "stacks"
        self.profiles = {}
        for path in sorted(directory.glob("*.json")):
            profile = StackProfile(**json.loads(path.read_text(encoding="utf-8")))
            if not profile.commands or any(
                not commands or any(not command or not all(isinstance(arg, str) for arg in command) for command in commands)
                for commands in profile.commands.values()
            ):
                raise ValueError(f"Invalid command profile: {profile.name}")
            self.profiles[profile.name] = profile

    def get(self, name):
        if name not in self.profiles:
            raise ValueError(f"Unsupported stack: {name}")
        return self.profiles[name]

    def detect(self, workspace):
        root = Path(workspace)
        matches = [profile.name for profile in self.profiles.values()
                   if any(self._matches(root, rule) for rule in profile.detection)]
        specific = [name for name in matches if name not in {"node", "python"}]
        if len(specific) == 1:
            return self.get(specific[0])
        if not matches:
            return self.get("generic")
        if len(specific) > 1 or len(matches) != 1:
            raise ValueError("Multiple stacks detected; select target and stack explicitly")
        return self.get(matches[0])

    @staticmethod
    def _matches(root, rule):
        if not all((root / name).is_file() for name in rule.get("files", [])):
            return False
        for name, content in rule.get("contains", {}).items():
            path = root / name
            if not path.is_file() or content not in path.read_text(encoding="utf-8"):
                return False
        dependencies = rule.get("dependencies", [])
        if dependencies:
            path = root / "package.json"
            if not path.is_file():
                return False
            package = json.loads(path.read_text(encoding="utf-8"))
            installed = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
            if not all(dependency in installed for dependency in dependencies):
                return False
        return bool(rule)


stacks = StackRegistry()