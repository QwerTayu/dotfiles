// mod の main.js を node で読み込むために、"herdr"・"gpui-kit"・"gpui-base" を mocks/ に差し替える。
// 使い方: node --import ./herdr-app/tests/register.mjs --test herdr-app/tests/
import { register } from "node:module";
register("./loader.mjs", import.meta.url);
