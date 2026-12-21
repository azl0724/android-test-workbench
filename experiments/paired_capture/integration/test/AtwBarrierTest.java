package dev.workbench.capture;

import java.util.Collections;

/** JVM-only fixtures, independent of the Android service, live UI and network. */
public final class AtwBarrierTest {
    private static final String APP = "dev.example.fixture";
    private static final String OPEN = "<node package=\"" + APP + "\"";
    private static int cases;

    private static String screen(String xml) {
        return "<?xml version=\"1.0\" encoding=\"UTF-8\"?><hierarchy rotation=\"0\">\n"
                + xml + "\n</hierarchy>";
    }

    private static String node(String attrs) {
        return OPEN + " " + attrs + "/>";
    }

    private static void check(boolean expected, String xml) {
        if (AtwBarrier.allows(APP, xml) != expected) {
            throw new AssertionError("barrier case " + (cases + 1));
        }
        ++cases;
    }

    public static void main(String[] args) {
        String ordinary = node("text='首页 &amp; 分类' displayed='true'");
        check(true, screen(ordinary));
        check(true, screen(node("resource-id='title' text='About permissions'")));
        check(true, screen(node("text='登录'") + node("text='Sign up' clickable='true'")));
        check(true, screen(node("resource-id='title' clickable='true' text='注册'")));
        check(true, screen(node("resource-id='subtitle' text='验证码'")));
        check(true, screen(node("resource-id='title' text='Catalogin'")));
        String hidden = OPEN + " displayed='false'>" + node("text='请先登录'") + "</node>";
        check(true, screen(hidden + ordinary));
        check(false, screen(hidden));
        check(false, screen(hidden + node("text='请先登录'")));

        for (String label : new String[] {"登录", "登陆", "注册", "验证码", "人机验证", "授权",
                "权限申请", "身份验证", "密码", "LOG IN", "Login", "Sign In", "SIGNIN", "Sign Up",
                "SignUp", "OTP", "Captcha", "Password", "Permission", "Authorize", "Verification Code"}) {
            check(false, screen(node("resource-id='fixture:id/dialog_title' text='" + label + "'")));
            check(false, screen(node("resource-id='heading' content-desc='" + label + "'")));
        }
        check(false, screen(node("resource-id='fixture:id/header' text='OTP?'")));
        for (String prompt : new String[] {"请先登录", "需要登录", "请输入验证码", "输入密码", "登录后继续",
                "请授予", "申请权限", "Sign in to continue", "Enter the code", "Enter code"}) {
            check(false, screen(node("clickable='true' content-desc='" + prompt + "'")));
        }
        check(false, screen(node("text='sign in&#xA0;' content-desc=' to continue'")));
        check(false, screen(node("text=' enter '") + node("content-desc=' the code '")));
        check(false, screen(node("password='true'")));
        check(false, screen(ordinary + node("displayed='false' password='TRUE'")));
        check(false, screen(ordinary + "<node package='android' resource-id='android:id/aerr_wait'/>"));
        check(false, screen(ordinary + "<node package='com.android.permissioncontroller'/>"));
        check(false, screen(ordinary + "<node package='dev.example.other'/>"));
        check(false, screen(ordinary + "<node/>"));
        check(false, screen(ordinary + "raw"));
        check(false, screen(""));
        check(false, null);
        check(false, "");
        check(false, "<hierarchy>" + ordinary);
        check(false, "<other>" + ordinary + "</other>");
        check(false, "<hierarchy package='other'>" + ordinary + "</hierarchy>");
        check(false, "<hierarchy xmlns='other'>" + ordinary + "</hierarchy>");
        check(false, "<!DOCTYPE hierarchy><hierarchy>" + ordinary + "</hierarchy>");
        check(false, screen(String.join("", Collections.nCopies(256, OPEN + ">"))
                + String.join("", Collections.nCopies(256, "</node>"))));
        check(false, screen(String.join("", Collections.nCopies(50_000, ordinary))));
        check(false, screen(node("text='" + new String(new char[PairedCapture.XML_LIMIT]) + "'")));
        System.out.println("AtwBarrier: " + cases + " passed");
    }
}
